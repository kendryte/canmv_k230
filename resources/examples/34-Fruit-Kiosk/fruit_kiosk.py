from libs.PipeLine import PipeLine
from libs.YOLO import YOLO11
from libs.Utils import *
from machine import Pin, FPIOA, TOUCH
import image
import os, sys, gc, time

# ---------------- Shop settings (EDIT THESE) ----------------
CURRENCY = "$"
VENDOR_PIN = "1234"       # CHANGE THIS: PIN for the vendor screen (prices and order list)
DEFAULT_PRICE_PER_G = {   # used until the vendor saves prices on screen
    "apple": 0.02,
    "banana": 0.012,
    "orange": 0.015,
}
# Data files live in the same folder as this script
try:
    APP_DIR = __file__[:__file__.rfind("/")] if "/" in __file__ else "."
except NameError:
    APP_DIR = "/sdcard/examples/34-Fruit_Kiosk"   # fallback if the IDE does not set __file__
PRICE_FILE = APP_DIR + "/prices.txt"
ORDER_FILE = APP_DIR + "/orders.csv"      # one line per paid order
COUNTER_FILE = APP_DIR + "/order_no.txt"  # last order number used
QR_FILE = APP_DIR + "/pay_qr.txt"   # payment QR as a text matrix (1 = black module)
MAX_ITEMS = 5             # items the cart can hold
MIN_WEIGHT_G = 5.0        # below this the scale counts as empty
STABLE_MS = 1000          # weight must be unchanged this long before a price is shown
MENU_TIMEOUT_MS = 30000   # vendor/cart screens close after this long without a tap
THANKS_MS = 5000          # how long the "thank you" screen stays
IDLE_SLEEP_MS = 60000     # no touch and nothing on the scale for this long -> sleep screen
ORDER_ROWS = 6            # orders shown on the vendor order list

HOLD_MS = 1500            # keep showing the last detected fruit this long if a frame misses it

# ---------------- HX711 (DT=GPIO46 header pin 16, SCK=GPIO43 header pin 15) ----------------
DT_PIN, SCK_PIN = 46, 43
SCALE_FILE = APP_DIR + "/hx711_scale.txt"

fpioa = FPIOA()
fpioa.set_function(DT_PIN, FPIOA.GPIO46)
fpioa.set_function(SCK_PIN, FPIOA.GPIO43)
dt = Pin(DT_PIN, Pin.IN, pull=Pin.PULL_NONE)
sck = Pin(SCK_PIN, Pin.OUT, pull=Pin.PULL_NONE, drive=7)
sck.value(0)

labels = ["apple", "banana", "orange"]


def read_raw(timeout_ms=500):
    t = time.ticks_ms()
    while dt.value():
        if time.ticks_diff(time.ticks_ms(), t) > timeout_ms:
            return None
        time.sleep_ms(1)
    v = 0
    for _ in range(24):
        sck.value(1)
        sck.value(0)
        v = (v << 1) | dt.value()
    sck.value(1)
    sck.value(0)
    return v - (1 << 24) if v & 0x800000 else v


def average(n=15):
    vals = []
    fails = 0
    while len(vals) < n:
        r = read_raw()
        if r is not None:
            vals.append(r)
        else:
            fails += 1
            if fails >= 3:
                raise RuntimeError("HX711 not responding - check DT/SCK wiring and power")
    vals.sort()
    drop = min(2, (n - 1) // 4)  # 2 from each end for n=15, 1 for n=5
    vals = vals[drop:len(vals) - drop]
    return sum(vals) / len(vals)


class Scale:
    """Non-blocking grams reader. Median over a window rejects glitch samples;
    the shown value only moves when the median changes by at least `deadband` g."""
    def __init__(self, offset, scale, window=10, deadband=2.0):
        self.offset = offset
        self.scale = scale
        self.window = window
        self.deadband = deadband
        self.buf = []
        self.grams = 0.0
        self.changed_at = time.ticks_ms()

    def update(self):
        if dt.value():          # DT high = no new sample yet
            return self.grams
        r = read_raw(10)
        if r is None:
            return self.grams
        self.buf.append((r - self.offset) / self.scale)
        if len(self.buf) > self.window:
            self.buf.pop(0)
        s = sorted(self.buf)
        med = s[len(s) // 2]
        if len(self.buf) < 3:
            return self.grams
        if abs(med - self.grams) >= self.deadband:
            self.grams = med
            self.changed_at = time.ticks_ms()
        if abs(self.grams) < 1.0:
            self.grams = 0.0
        return self.grams

    def stable(self):
        return time.ticks_diff(time.ticks_ms(), self.changed_at) >= STABLE_MS


# ---------------- Prices and orders (saved on the SD card) ----------------
def load_prices():
    prices = dict(DEFAULT_PRICE_PER_G)
    try:
        with open(PRICE_FILE) as f:
            for line in f:
                parts = line.split()
                if len(parts) == 2 and parts[0] in prices:
                    prices[parts[0]] = float(parts[1])
    except OSError:
        pass
    return prices


def save_prices(prices):
    try:
        with open(PRICE_FILE, "w") as f:
            for k in labels:
                f.write("%s %.4f\n" % (k, prices[k]))
        return True
    except OSError as e:
        print("price save failed:", e)
        return False


def last_order_no():
    try:
        with open(COUNTER_FILE) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return 0


def append_order(no, stamp, items, total):
    """Bump the order counter first (so a number is never reused), then write the order line.
    Returns True if the order line was saved."""
    try:
        with open(COUNTER_FILE, "w") as f:
            f.write(str(no))
    except OSError as e:
        print("counter save failed:", e)
    try:
        with open(ORDER_FILE, "a") as f:
            f.write("%04d,%s,%s,%.2f\n" % (no, stamp, items, total))
        return True
    except OSError as e:
        print("order save failed:", e)
        return False


def read_orders():
    """Return (count, sum, last ORDER_ROWS rows newest first); each row is (no, stamp, n_items, total)."""
    count = 0
    total = 0.0
    last = []
    try:
        with open(ORDER_FILE) as f:
            for line in f:
                p = line.strip().split(",")
                if len(p) != 4:
                    continue
                try:
                    t = float(p[3])
                except ValueError:
                    continue
                count += 1
                total += t
                n_items = p[2].count(";") + 1 if p[2] else 0
                last.append((p[0], p[1], n_items, t))
                if len(last) > ORDER_ROWS:
                    last.pop(0)
    except OSError:
        pass
    last.reverse()
    return count, total, last


# ---------------- Touch UI (layout designed for an 800x480 screen) ----------------
KEYS = []
for _r, _row in enumerate([["1", "2", "3"], ["4", "5", "6"], ["7", "8", "9"], [".", "0", "DEL"]]):
    for _c, _lab in enumerate(_row):
        KEYS.append((_lab, 40 + _c * 140, 110 + _r * 90, 130, 80))
OK_RECT = (500, 110, 250, 170)
CANCEL_RECT = (500, 290, 250, 170)
MAIN_BTN = (640, 10, 150, 50)
ADD_BTN = (560, 380, 220, 80)
CART_BTN = (20, 380, 330, 80)
MENU_ROWS = [(40, 100 + i * 90, 720, 80) for i in range(len(labels))]
BACK_RECT = (40, 400, 200, 60)
ORDERS_BTN = (260, 400, 240, 60)
TARE_BTN = (520, 400, 240, 60)
PIN_MAX_FAILS = 3         # wrong PINs allowed before a lockout
PIN_LOCK_MS = 30000       # lockout length
ORDERS_BACK = (40, 410, 200, 60)
CART_REMOVE = [(690, 72 + i * 58, 80, 50) for i in range(MAX_ITEMS)]
CART_BACK = (40, 410, 180, 60)
CART_PAY = (240, 410, 520, 60)
PAY_BACK = (40, 410, 200, 60)
PAY_CONFIRM = (260, 410, 500, 60)
QR_BOX = (30, 60, 350, 340)


def load_qr(path, px=7, border=4):
    """Build the payment QR from a text matrix (one row per line, 1 = black module)."""
    try:
        with open(path) as f:
            rows = [ln.strip() for ln in f if ln.strip()]
    except OSError as e:
        print("no payment QR file:", e)
        return None
    n = len(rows)
    side = (n + 2 * border) * px
    img = image.Image(side, side, image.ARGB8888)
    img.draw_rectangle(0, 0, side, side, color=(255, 255, 255), thickness=1, fill=True)
    for r in range(n):
        row = rows[r]
        for c in range(len(row)):
            if row[c] == "1":
                img.draw_rectangle((c + border) * px, (r + border) * px, px, px,
                                   color=(0, 0, 0), thickness=1, fill=True)
    return img


def hit(x, y, r):
    return r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3]


class UI:
    def __init__(self, W, H):
        self.W = W
        self.H = H
        self.fx = W / 800.0
        self.fy = H / 480.0
        self.state = "main"      # main / pin / menu / edit / orders / cart / pay / thanks
        self.entry = ""
        self.msg = ""
        self.edit_fruit = None
        self.cart = []           # list of (name, grams, price)
        self.cur = None          # (name, grams, price) that Add would add right now
        self.armed = True        # becomes True again once the platform is empty
        self.order_no = 1        # number shown on the pay screen
        self.paid_total = 0.0
        self.paid_order = 0
        self.save_ok = True
        self.orders = (0, 0.0, [])
        self.last_tap = time.ticks_ms()
        self.qr = load_qr(QR_FILE)
        self.pin_fails = 0
        self.locked_until = 0
        self.tare_req = False    # set by the vendor menu, handled in the main loop

    def total(self):
        t = 0.0
        for it in self.cart:
            t += it[2]
        return t

    def button(self, osd, r, text, size=34, color=(60, 60, 60)):
        x, y, w, h = r
        osd.draw_rectangle(int(x * self.fx), int(y * self.fy), int(w * self.fx), int(h * self.fy),
                           color=color, thickness=2, fill=True)
        tx = x + (w - len(text) * size * 0.55) / 2
        ty = y + (h - size * 1.2) / 2
        osd.draw_string_advanced(int(tx * self.fx), int(ty * self.fy), size, text, color=(255, 255, 255))

    def text(self, osd, x, y, size, s, color=(255, 255, 255)):
        osd.draw_string_advanced(int(x * self.fx), int(y * self.fy), size, s, color=color)

    def check_timeout(self):
        if self.state == "thanks":
            if time.ticks_diff(time.ticks_ms(), self.last_tap) > THANKS_MS:
                self.state = "main"
        elif self.state != "main" and time.ticks_diff(time.ticks_ms(), self.last_tap) > MENU_TIMEOUT_MS:
            self.state = "main"
            self.entry = ""
            self.msg = ""

    def tap(self, x, y, prices):
        self.last_tap = time.ticks_ms()
        self.msg = ""
        if self.state == "thanks":
            self.state = "main"          # a tap dismisses the thank-you screen
        elif self.state == "main":
            if hit(x, y, MAIN_BTN):
                self.state = "pin"
                self.entry = ""
            elif hit(x, y, CART_BTN):
                self.state = "cart"
            elif hit(x, y, ADD_BTN) and self.cur is not None:
                if len(self.cart) < MAX_ITEMS:
                    self.cart.append(self.cur)
                    self.cur = None
                    self.armed = False
        elif self.state in ("pin", "edit"):
            if hit(x, y, CANCEL_RECT):
                self.state = "main" if self.state == "pin" else "menu"
                self.entry = ""
            elif hit(x, y, OK_RECT):
                self.confirm(prices)
            else:
                for lab, kx, ky, kw, kh in KEYS:
                    if hit(x, y, (kx, ky, kw, kh)):
                        self.key(lab)
                        break
        elif self.state == "menu":
            if hit(x, y, BACK_RECT):
                self.state = "main"
            elif hit(x, y, ORDERS_BTN):
                self.orders = read_orders()
                self.state = "orders"
            elif hit(x, y, TARE_BTN):
                self.tare_req = True
            else:
                for i, r in enumerate(MENU_ROWS):
                    if hit(x, y, r):
                        self.edit_fruit = labels[i]
                        self.entry = ""
                        self.state = "edit"
        elif self.state == "orders":
            if hit(x, y, ORDERS_BACK):
                self.state = "menu"
        elif self.state == "cart":
            if hit(x, y, CART_BACK):
                self.state = "main"
            elif hit(x, y, CART_PAY) and self.cart:
                self.order_no = last_order_no() + 1
                self.state = "pay"
            else:
                for i, r in enumerate(CART_REMOVE):
                    if i < len(self.cart) and hit(x, y, r):
                        self.cart.pop(i)
                        break
        elif self.state == "pay":
            if hit(x, y, PAY_BACK):
                self.state = "cart"
            elif hit(x, y, PAY_CONFIRM):
                self.complete_order()

    def complete_order(self):
        t = time.localtime()
        stamp = "%04d-%02d-%02d %02d:%02d:%02d" % (t[0], t[1], t[2], t[3], t[4], t[5])
        items = ";".join(["%s:%dg:%.2f" % (it[0], it[1], it[2]) for it in self.cart])
        self.paid_total = self.total()
        self.paid_order = self.order_no
        self.save_ok = append_order(self.order_no, stamp, items, self.paid_total)
        print("ORDER %04d %s total %.2f saved=%s" % (self.order_no, stamp, self.paid_total, self.save_ok))
        self.cart = []
        self.state = "thanks"

    def key(self, lab):
        if lab == "DEL":
            self.entry = self.entry[:-1]
        elif lab == ".":
            if self.state == "edit" and "." not in self.entry:
                self.entry += "."
        elif len(self.entry) < 8:
            self.entry += lab

    def confirm(self, prices):
        if self.state == "pin":
            now = time.ticks_ms()
            if self.locked_until and time.ticks_diff(self.locked_until, now) > 0:
                self.msg = "Locked - try again later"
            elif self.entry == VENDOR_PIN:
                self.pin_fails = 0
                self.state = "menu"
            else:
                self.pin_fails += 1
                if self.pin_fails >= PIN_MAX_FAILS:
                    self.pin_fails = 0
                    self.locked_until = time.ticks_add(now, PIN_LOCK_MS)
                    self.msg = "Too many tries - locked 30 s"
                else:
                    self.msg = "Wrong PIN"
            self.entry = ""
        else:
            try:
                v = float(self.entry)
            except ValueError:
                v = 0.0
            if v > 0:
                prices[self.edit_fruit] = v
                self.msg = "Saved" if save_prices(prices) else "Could not save to SD card"
                self.state = "menu"
            else:
                self.msg = "Enter a price above 0"
            self.entry = ""

    def draw_main_buttons(self, osd):
        self.button(osd, MAIN_BTN, "Vendor", size=28, color=(70, 70, 70))
        n = len(self.cart)
        self.button(osd, CART_BTN, "Cart (%d)  %s%.2f" % (n, CURRENCY, self.total()), size=30, color=(30, 60, 120))
        if self.cur is not None:
            if n < MAX_ITEMS:
                self.button(osd, ADD_BTN, "Add", size=44, color=(30, 110, 30))
            else:
                self.button(osd, ADD_BTN, "Cart full", size=32, color=(100, 100, 100))

    def draw_sleep(self, osd):
        osd.clear()
        osd.draw_rectangle(0, 0, self.W, self.H, color=(0, 0, 0), thickness=1, fill=True)
        self.text(osd, 230, 220, 32, "Touch the screen to start", color=(90, 90, 90))

    def draw(self, osd, prices):
        osd.clear()
        osd.draw_rectangle(0, 0, int(800 * self.fx), int(480 * self.fy), color=(0, 0, 0), thickness=1, fill=True)
        if self.state == "pin":
            self.text(osd, 40, 20, 36, "Vendor PIN")
            self.text(osd, 40, 60, 40, "*" * len(self.entry), color=(255, 255, 0))
            self.draw_keypad(osd)
        elif self.state == "edit":
            self.text(osd, 40, 20, 34, "%s: price per gram (%s)" % (self.edit_fruit, CURRENCY))
            self.text(osd, 40, 58, 40, self.entry if self.entry else "0", color=(255, 255, 0))
            self.draw_keypad(osd)
        elif self.state == "menu":
            self.text(osd, 40, 20, 36, "Tap a fruit to change its price")
            for i, r in enumerate(MENU_ROWS):
                k = labels[i]
                self.button(osd, r, "%s   %s%.4f / g" % (k, CURRENCY, prices[k]), size=36, color=(30, 90, 30))
            self.button(osd, BACK_RECT, "Done", size=32, color=(120, 40, 40))
            self.button(osd, ORDERS_BTN, "Orders", size=32, color=(30, 60, 120))
            self.button(osd, TARE_BTN, "Zero scale", size=32, color=(90, 60, 20))
        elif self.state == "orders":
            count, total, rows = self.orders
            self.text(osd, 40, 15, 32, "Orders: %d   Sum %s%.2f" % (count, CURRENCY, total), color=(0, 255, 255))
            if not rows:
                self.text(osd, 40, 80, 32, "No orders yet", color=(200, 200, 200))
            for i, row in enumerate(rows):
                self.text(osd, 40, 65 + i * 52, 28, "#%s  %s  %d items  %s%.2f" % (row[0], row[1][5:16], row[2], CURRENCY, row[3]))
            self.button(osd, ORDERS_BACK, "Back", size=32, color=(70, 70, 70))
        elif self.state == "cart":
            self.text(osd, 40, 15, 34, "Your fruit")
            self.text(osd, 400, 15, 34, "Total %s%.2f" % (CURRENCY, self.total()), color=(0, 255, 255))
            if not self.cart:
                self.text(osd, 40, 90, 32, "Cart is empty", color=(200, 200, 200))
            for i, it in enumerate(self.cart):
                self.text(osd, 40, 80 + i * 58, 32, "%d. %s  %d g  %s%.2f" % (i + 1, it[0], it[1], CURRENCY, it[2]))
                self.button(osd, CART_REMOVE[i], "X", size=32, color=(120, 40, 40))
            self.button(osd, CART_BACK, "Back", size=32, color=(70, 70, 70))
            self.button(osd, CART_PAY, "Pay  %s%.2f" % (CURRENCY, self.total()), size=36, color=(30, 110, 30))
        elif self.state == "pay":
            bx, by, bw, bh = QR_BOX
            osd.draw_rectangle(int(bx * self.fx), int(by * self.fy), int(bw * self.fx), int(bh * self.fy),
                               color=(255, 255, 255), thickness=1, fill=True)
            if self.qr is not None:
                s = self.fx
                osd.draw_image(self.qr, int((bx + 10) * self.fx), int((by + 10) * self.fy), x_scale=s, y_scale=s)
            else:
                osd.draw_string_advanced(int((bx + 20) * self.fx), int((by + 140) * self.fy), 30,
                                         "No QR image set", color=(0, 0, 0))
            self.text(osd, 420, 20, 32, "Order %04d" % self.order_no, color=(255, 255, 0))
            self.text(osd, 420, 65, 32, "Total to pay")
            self.text(osd, 420, 110, 64, "%s%.2f" % (CURRENCY, self.total()), color=(0, 255, 255))
            self.text(osd, 420, 210, 28, "1. Scan the QR code")
            self.text(osd, 420, 250, 28, "2. Enter this amount")
            self.text(osd, 420, 290, 28, "3. Note: Order %04d" % self.order_no)
            self.text(osd, 420, 330, 28, "4. Then tap 'I have paid'")
            self.button(osd, PAY_BACK, "Back", size=32, color=(70, 70, 70))
            self.button(osd, PAY_CONFIRM, "I have paid", size=36, color=(30, 110, 30))
        elif self.state == "thanks":
            self.text(osd, 200, 120, 64, "Thank you!", color=(0, 255, 0))
            self.text(osd, 200, 220, 40, "Order %04d" % self.paid_order, color=(255, 255, 0))
            self.text(osd, 200, 275, 40, "Paid %s%.2f" % (CURRENCY, self.paid_total))
            if not self.save_ok:
                self.text(osd, 200, 340, 28, "(order record could not be saved)", color=(255, 120, 120))
        if self.msg:
            self.text(osd, 300, 20 if self.state != "menu" else 380, 32, self.msg, color=(255, 120, 120))

    def draw_keypad(self, osd):
        for lab, kx, ky, kw, kh in KEYS:
            self.button(osd, (kx, ky, kw, kh), lab, size=36)
        self.button(osd, OK_RECT, "OK", size=48, color=(30, 110, 30))
        self.button(osd, CANCEL_RECT, "Cancel", size=40, color=(120, 40, 40))


# ---------------- Fruit detection ----------------
kmodel_path = "/sdcard/examples/kmodel/fruit_det_yolo11n_320.kmodel"
model_input_size = [320, 320]
display_mode = "lcd"     # change to "hdmi" if you use an HDMI monitor
display_size = None
rgb888p_size = [640, 360]
confidence_threshold = 0.5
nms_threshold = 0.45

pl = None
yolo = None
try:
    with open(SCALE_FILE) as f:
        _, scale_factor = [float(x) for x in f.read().split()]
    prices = load_prices()
    tp = TOUCH(0)

    print("Keep the platform EMPTY - zeroing in 3 s")
    time.sleep(3)
    offset = average()
    print("offset =", offset, " scale =", scale_factor)
    scale = Scale(offset, scale_factor)

    assert os.stat(kmodel_path)[6] > 0, "kmodel missing: " + kmodel_path
    pl = PipeLine(rgb888p_size=rgb888p_size, display_mode=display_mode, display_size=display_size)
    pl.create()
    display_size = pl.get_display_size()
    ui = UI(display_size[0], display_size[1])

    yolo = YOLO11(task_type="detect", mode="video", kmodel_path=kmodel_path, labels=labels,
                  rgb888p_size=rgb888p_size, model_input_size=model_input_size,
                  display_size=display_size, conf_thresh=confidence_threshold,
                  nms_thresh=nms_threshold, max_boxes_num=50, debug_mode=0)
    yolo.config_preprocess()

    last_print = 0
    sleeping = False
    slept_drawn = False
    last_activity = time.ticks_ms()
    held_name = None
    held_at = 0
    while True:
        img = pl.get_frame()
        grams = scale.update()
        now = time.ticks_ms()

        pts = tp.read(1)
        touched = len(pts) > 0 and pts[0].event == TOUCH.EVENT_DOWN

        if sleeping:
            if touched or grams >= MIN_WEIGHT_G:
                sleeping = False
                touched = False          # the waking tap is not passed on to the buttons
                last_activity = now
                ui.last_tap = now
            else:
                if not slept_drawn:
                    ui.draw_sleep(pl.osd_img)
                    slept_drawn = True
                pl.show_image()
                time.sleep_ms(100)       # no AI work while asleep
                continue

        if touched or grams >= MIN_WEIGHT_G or ui.state != "main":
            last_activity = now
        elif time.ticks_diff(now, last_activity) > IDLE_SLEEP_MS:
            sleeping = True
            slept_drawn = False
            continue

        res = yolo.run(img)

        # best detection
        name = None
        if res and len(res[0]) > 0:
            best = 0
            for i in range(len(res[2])):
                if res[2][i] > res[2][best]:
                    best = i
            name = labels[int(res[1][best])]
        if name is not None:
            held_name = name
            held_at = now
        elif held_name is not None and time.ticks_diff(now, held_at) < HOLD_MS:
            name = held_name

        on_scale = grams >= MIN_WEIGHT_G
        if not on_scale:
            ui.armed = True       # platform is empty again: next fruit may be added
            if not (res and len(res[0]) > 0):
                name = None       # nothing on the scale and nothing seen: drop the held (stale) fruit
                held_name = None
        ui.cur = None
        if name is not None and on_scale and scale.stable() and ui.armed:
            ui.cur = (name, int(round(grams)), round(grams * prices[name], 2))

        if touched:
            ui.tap(pts[0].x, pts[0].y, prices)
        if ui.tare_req:
            ui.tare_req = False
            try:
                scale.offset = average()
                scale.buf = []
                scale.grams = 0.0
                scale.changed_at = time.ticks_ms()
                ui.msg = "Scale zeroed"
            except RuntimeError as e:
                ui.msg = "Zero failed"
                print(e)
        ui.check_timeout()

        osd = pl.osd_img
        if ui.state != "main":
            ui.draw(osd, prices)
        else:
            yolo.draw_result(res, osd)    # clears osd and draws boxes

            if on_scale and not ui.armed:
                # fruit was just added/paid and is still on the platform: no price, just a prompt
                if ui.cart:
                    osd.draw_string_advanced(10, 10, 40, "Added to cart", color=(0, 255, 0))
                    osd.draw_string_advanced(10, 60, 36, "Remove it to weigh the next", color=(255, 200, 0))
                else:
                    osd.draw_string_advanced(10, 10, 40, "Please remove the fruit", color=(255, 200, 0))
            elif name is None and not on_scale:
                osd.draw_string_advanced(10, 10, 40, "Place fruit on the scale", color=(255, 255, 255))
            elif name is None:
                osd.draw_string_advanced(10, 10, 40, "%.0f g" % grams, color=(255, 255, 0))
                osd.draw_string_advanced(10, 60, 40, "Show fruit to camera", color=(255, 255, 255))
            elif not on_scale:
                osd.draw_string_advanced(10, 10, 40, name, color=(0, 255, 0))
                osd.draw_string_advanced(10, 60, 40, "Put it on the scale", color=(255, 255, 255))
            else:
                price = grams * prices[name]
                osd.draw_string_advanced(10, 10, 40, name, color=(0, 255, 0))
                osd.draw_string_advanced(10, 60, 40, "%.0f g" % grams, color=(255, 255, 0))
                if scale.stable():
                    osd.draw_string_advanced(10, 110, 48, "%s%.2f" % (CURRENCY, price), color=(0, 255, 255))
                    osd.draw_string_advanced(10, 170, 28, "%s%.4f per g" % (CURRENCY, prices[name]), color=(200, 200, 200))
                    if not ui.armed:
                        osd.draw_string_advanced(10, 205, 28, "Remove fruit to add the next", color=(255, 200, 0))
                else:
                    osd.draw_string_advanced(10, 110, 40, "Weighing...", color=(255, 255, 255))
            ui.draw_main_buttons(osd)
        pl.show_image()

        if time.ticks_diff(now, last_print) > 500:
            print("%s  %.1f g  ui=%s cart=%d" % (name, grams, ui.state, len(ui.cart)))
            last_print = now
        gc.collect()

except BaseException as e:
    sys.print_exception(e)
finally:
    if yolo is not None:
        yolo.deinit()
    if pl is not None:
        pl.destroy()
