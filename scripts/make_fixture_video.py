"""Generate the synthetic webinar used to test the pipeline end to end and the blur.

It draws a fake hotel-management app ("HotelDesk") with a guest table containing invented
personal data (names, emails, booking and rewards numbers, a phone, a test card number, an
address), a scroll, a popup, the presenter's name, hotel names and prices.
Alongside the video it writes:

- `stt.json`: a scripted Italian transcript for the `fake` STT provider;
- `ground_truth.json`: every text item with its category, whether it must stay visible, and its
  on-screen box for every frame in which it is visible (clipped to the viewport).

All data is invented. Usage:
    uv run python scripts/make_fixture_video.py --out tests/.cache/fixture --duration 150
"""

from __future__ import annotations

import argparse
import json
import random
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

BASE_W, BASE_H = 1280, 720
FONT = cv2.FONT_HERSHEY_SIMPLEX

GUESTS = [
    ("Mario Rossi", "mario.rossi@example.com"),
    ("Giulia Bianchi", "g.bianchi@example.org"),
    ("Luca Ferrari", "luca.ferrari@example.net"),
    ("Sara Esposito", "sara.esposito@example.com"),
    ("Paolo Romano", "p.romano@example.it"),
    ("Chiara Colombo", "chiara.colombo@example.com"),
    ("Marco Ricci", "marco.ricci@example.org"),
    ("Elena Marino", "elena.marino@example.net"),
    ("Davide Greco", "d.greco@example.com"),
    ("Anna Conti", "anna.conti@example.it"),
    ("Simone Gallo", "simone.gallo@example.com"),
    ("Laura Costa", "laura.costa@example.org"),
]
HOTELS = ["Hotel Aurora", "Grand Hotel Lago", "Villa Serena", "Hotel Duomo"]
SENTENCES = [
    "Buongiorno a tutti e benvenuti a questo webinar.",
    "Oggi vediamo come gestire le prenotazioni dal gestionale.",
    "Per prima cosa apriamo il menu Prenotazioni in alto a sinistra.",
    "Qui troviamo la tabella con tutti gli ospiti in arrivo.",
    "Ogni riga mostra il nome, l'email e il numero di prenotazione.",
    "Scorriamo la tabella per vedere gli arrivi della settimana.",
    "Cliccando su una riga si apre il dettaglio dell'ospite.",
    "Nel dettaglio vediamo i contatti e il metodo di pagamento.",
    "Chiudiamo il dettaglio e passiamo alla dashboard.",
    "La dashboard riassume le tariffe medie per ogni hotel.",
    "Il revenue per camera disponibile è l'indicatore più importante.",
    "Confrontiamo le tariffe tra la settimana e il weekend.",
    "Questo ci aiuta a decidere quando alzare i prezzi.",
    "Grazie a tutti, alla prossima.",
]


def _booking(i: int, rng: random.Random) -> str:
    """The three booking formats seen in the real system: 1-2026-<11>, <11> or <9> digits."""
    digits = "".join(str(rng.randint(0, 9)) for _ in range(11))
    return [f"1-2026-{digits}", digits, digits[:9]][i % 3]


@dataclass
class Item:
    id: str
    text: str
    category: str  # person_name, email, booking_number, rewards_number, phone, card_number,
    #               address, presenter, hotel_name, price, ui
    keep: bool
    frames: list[list[float]] = field(default_factory=list)


@dataclass
class Layout:
    w: int
    h: int

    @property
    def s(self) -> float:
        return self.w / BASE_W

    def px(self, v: float) -> int:
        return round(v * self.s)


def _text_box(text: str, x: int, y: int, scale: float, thick: int) -> tuple[int, int, int, int]:
    (tw, th), base = cv2.getTextSize(text, FONT, scale, thick)
    return x, y - th, x + tw, y + base


def _put(img: np.ndarray, text: str, x: int, y: int, scale: float, thick: int = 1,
         color: tuple[int, int, int] = (30, 30, 30)) -> tuple[int, int, int, int]:  # fmt: skip
    cv2.putText(img, text, (x, y), FONT, scale, color, thick, cv2.LINE_AA)
    return _text_box(text, x, y, scale, thick)


class Scene:
    """Draws frame `t` and reports the visible boxes of every text item."""

    def __init__(self, lay: Layout, duration: float, presenter: str, rng: random.Random) -> None:
        self.lay, self.d, self.presenter = lay, duration, presenter
        self.items: dict[str, Item] = {}
        self.rows = []
        for i, (name, email) in enumerate(GUESTS):
            self.rows.append({
                "name": name, "email": email,
                "booking": _booking(i, rng),
                "hotel": HOTELS[i % len(HOTELS)],
                "price": f"EUR {rng.randint(89, 420)},00",
            })  # fmt: skip
        self.table_canvas, self.table_boxes = self._draw_table()

    # timeline, as fractions of the duration
    def phase(self, t: float) -> str:
        f = t / self.d
        if f < 0.15:
            return "home"
        if f < 0.60:
            return "table"
        if f < 0.70:
            return "popup"
        return "dashboard"

    def scroll(self, t: float) -> float:
        lay = self.lay
        start, end = 0.35 * self.d, 0.45 * self.d
        total = 6 * lay.px(48)
        if t <= start:
            return 0.0
        if t >= end:
            return float(total)
        return total * (t - start) / (end - start)

    def _item(self, key: str, text: str, category: str, keep: bool) -> Item:
        if key not in self.items:
            self.items[key] = Item(id=key, text=text, category=category, keep=keep)
        return self.items[key]

    def _draw_table(self) -> tuple[np.ndarray, list[tuple[str, str, str, bool, tuple[int, ...]]]]:
        lay = self.lay
        row_h = lay.px(48)
        canvas = np.full((row_h * len(self.rows), lay.px(1180), 3), 255, np.uint8)
        cols = [lay.px(10), lay.px(230), lay.px(540), lay.px(760), lay.px(990)]
        scale = 0.6 * lay.s
        boxes = []
        for r, row in enumerate(self.rows):
            y = r * row_h + lay.px(32)
            if r % 2:
                cv2.rectangle(canvas, (0, r * row_h), (canvas.shape[1], (r + 1) * row_h),
                              (245, 245, 245), -1)  # fmt: skip
            fields = [("name", "person_name", False), ("email", "email", False),
                      ("booking", "booking_number", False), ("hotel", "hotel_name", True),
                      ("price", "price", True)]  # fmt: skip
            for c, (key, cat, keep) in enumerate(fields):
                box = _put(canvas, row[key], cols[c], y, scale)
                boxes.append((f"r{r}_{key}", row[key], cat, keep, box))
        return canvas, boxes

    def render(self, t: float) -> np.ndarray:
        lay = self.lay
        img = np.full((lay.h, lay.w, 3), 250, np.uint8)
        visible: list[tuple[Item, tuple[int, int, int, int]]] = []

        cv2.rectangle(img, (0, 0), (lay.w, lay.px(60)), (120, 60, 20), -1)
        app = _put(img, "HotelDesk", lay.px(20), lay.px(40), 0.9 * lay.s, 2, (255, 255, 255))
        visible.append((self._item("app", "HotelDesk", "ui", True), app))
        label = f"Relatore: {self.presenter}"
        pres = _put(img, label, lay.px(880), lay.px(40), 0.6 * lay.s, 1, (255, 255, 255))
        visible.append((self._item("presenter", label, "presenter", True), pres))

        phase = self.phase(t)
        if phase == "home":
            box = _put(img, "Benvenuto nel gestionale", lay.px(80), lay.px(200), 1.2 * lay.s, 2)
            visible.append((self._item("welcome", "Benvenuto nel gestionale", "ui", True), box))
        elif phase in ("table", "popup"):
            table = self._render_table(img, t)
            if phase == "popup":
                popup, rect = self._render_popup(img)
                table = _occlude(table, rect)
                visible += table + popup
            else:
                visible += table
        else:
            visible += self._render_dashboard(img)

        for item, (x1, y1, x2, y2) in visible:
            item.frames.append([round(t, 3), x1, y1, x2, y2])
        return img

    def _render_table(self, img: np.ndarray, t: float) -> list[tuple[Item, tuple[int, ...]]]:
        lay = self.lay
        top, left = lay.px(140), lay.px(50)
        view_h = 6 * lay.px(48)
        header = ["Ospite", "Email", "Prenotazione", "Hotel", "Prezzo"]
        cols = [lay.px(10), lay.px(230), lay.px(540), lay.px(760), lay.px(990)]
        out = []
        for c, h in enumerate(header):
            box = _put(img, h, left + cols[c], top - lay.px(12), 0.65 * lay.s, 2)
            out.append((self._item(f"h{c}", h, "ui", True), box))
        off = int(round(self.scroll(t)))
        canvas = self.table_canvas
        crop = canvas[off : off + view_h]
        img[top : top + crop.shape[0], left : left + crop.shape[1]] = crop
        cv2.rectangle(img, (left, top), (left + canvas.shape[1], top + view_h), (180, 180, 180), 1)
        for key, text, cat, keep, (x1, y1, x2, y2) in self.table_boxes:
            y1v, y2v = y1 - off, y2 - off
            if y2v <= 0 or y1v >= view_h:
                continue
            box = (left + x1, top + max(y1v, 0), left + x2, top + min(y2v, view_h))
            out.append((self._item(key, text, cat, keep), box))
        return out

    def _render_popup(
        self, img: np.ndarray
    ) -> tuple[list[tuple[Item, tuple[int, ...]]], tuple[int, int, int, int]]:
        lay = self.lay
        x1, y1, x2, y2 = lay.px(700), lay.px(380), lay.px(1240), lay.px(690)
        cv2.rectangle(img, (x1, y1), (x2, y2), (255, 255, 255), -1)
        cv2.rectangle(img, (x1, y1), (x2, y2), (120, 60, 20), 2)
        lines = [  # (key, label drawn before the value, value, category)
            ("p_name", "Ospite:", "Mario Rossi", "person_name"),
            ("p_email", "", "mario.rossi@example.com", "email"),
            ("p_phone", "Tel.", "+39 347 123 4567", "phone"),
            ("p_card", "Carta", "4111 1111 1111 1111", "card_number"),
            ("p_rewards", "Member ID", "6006637805278959", "rewards_number"),
            ("p_address", "", "Via Roma 12, 20121 Milano", "address"),
        ]
        out = []
        scale = 0.6 * lay.s
        space = cv2.getTextSize(" ", FONT, scale, 1)[0][0]
        for i, (key, label, value, cat) in enumerate(lines):
            x, y = x1 + lay.px(20), y1 + lay.px(45) + i * lay.px(44)
            if label:
                lbox = _put(img, label, x, y, scale)
                out.append((self._item(f"{key}_label", label, "ui", True), lbox))
                x = lbox[2] + space
            box = _put(img, value, x, y, scale)
            out.append((self._item(key, value, cat, False), box))
        return out, (x1, y1, x2, y2)

    def _render_dashboard(self, img: np.ndarray) -> list[tuple[Item, tuple[int, ...]]]:
        lay = self.lay
        out = []
        title = _put(img, "Tariffa media per hotel", lay.px(80), lay.px(140), 0.9 * lay.s, 2)
        out.append((self._item("dash_title", "Tariffa media per hotel", "ui", True), title))
        for i, hotel in enumerate(HOTELS):
            y = lay.px(220) + i * lay.px(70)
            hb = _put(img, hotel, lay.px(100), y, 0.75 * lay.s, 2)
            price = f"EUR {150 + 40 * i},00"
            pb = _put(img, price, lay.px(600), y, 0.75 * lay.s, 2)
            out.append((self._item(f"d_hotel{i}", hotel, "hotel_name", True), hb))
            out.append((self._item(f"d_price{i}", price, "price", True), pb))
        return out


def _occlude(
    boxes: list[tuple[Item, tuple[int, ...]]], rect: tuple[int, int, int, int]
) -> list[tuple[Item, tuple[int, ...]]]:
    """Drop text hidden under `rect`; cut text that disappears under its left edge."""
    rx1, ry1, rx2, ry2 = rect
    out = []
    for item, (x1, y1, x2, y2) in boxes:
        if y2 <= ry1 or y1 >= ry2 or x2 <= rx1 or x1 >= rx2:
            out.append((item, (x1, y1, x2, y2)))
        elif x1 < rx1:
            out.append((item, (x1, y1, rx1, y2)))
    return out


def scripted_words(duration: float, rng: random.Random) -> list[dict[str, float | str]]:
    words: list[dict[str, float | str]] = []
    t, i = 1.0, 0
    while t < duration - 3:
        sentence = SENTENCES[i % len(SENTENCES)].split()
        length = min(len(sentence) * rng.uniform(0.32, 0.42), duration - 1 - t)
        per = length / len(sentence)
        for k, w in enumerate(sentence):
            start = t + k * per
            words.append({"text": w, "start": round(start, 3), "end": round(start + per * 0.85, 3)})
        t += length + rng.choice([0.3, 0.5, 1.0, 2.0])
        i += 1
    return words


def make_fixture(out: Path, duration: float = 150.0, fps: int = 10, width: int = 640,
                 height: int = 360, seed: int = 7,
                 presenter: str = "Anna Bianchi") -> dict[str, Path]:  # fmt: skip
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    lay = Layout(width, height)
    scene = Scene(lay, duration, presenter, rng)
    video = out / "video.mp4"
    cmd = [
        "ffmpeg", "-v", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{width}x{height}", "-r", str(fps), "-i", "-",
        "-f", "lavfi", "-i", f"sine=frequency=220:sample_rate=48000:duration={duration}",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-shortest", str(video),
    ]  # fmt: skip
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    assert proc.stdin is not None
    for n in range(round(duration * fps)):
        proc.stdin.write(scene.render(n / fps).tobytes())
    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError("ffmpeg failed to encode the fixture video")

    stt = out / "stt.json"
    stt.write_text(json.dumps({"duration": duration, "words": scripted_words(duration, rng)},
                              ensure_ascii=False), encoding="utf-8")  # fmt: skip
    truth = out / "ground_truth.json"
    truth.write_text(json.dumps({
        "fps": fps, "width": width, "height": height, "duration": duration,
        "presenter": presenter,
        "items": [vars(i) for i in scene.items.values()],
    }, ensure_ascii=False), encoding="utf-8")  # fmt: skip
    return {"video": video, "stt": stt, "ground_truth": truth}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--duration", type=float, default=150.0)
    parser.add_argument("--fps", type=int, default=10)
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=360)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--presenter", default="Anna Bianchi")
    a = parser.parse_args()
    paths = make_fixture(a.out, a.duration, a.fps, a.width, a.height, a.seed, a.presenter)
    for name, path in paths.items():
        print(f"{name}: {path}")


if __name__ == "__main__":
    main()
