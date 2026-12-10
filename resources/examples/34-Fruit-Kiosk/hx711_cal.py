from machine import Pin, FPIOA
import time

DT_PIN, SCK_PIN = 46, 43
KNOWN_G = 20.0

fpioa = FPIOA()
fpioa.set_function(DT_PIN, FPIOA.GPIO46)
fpioa.set_function(SCK_PIN, FPIOA.GPIO43)
dt = Pin(DT_PIN, Pin.IN, pull=Pin.PULL_NONE)
sck = Pin(SCK_PIN, Pin.OUT, pull=Pin.PULL_NONE, drive=7)
sck.value(0)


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
    drop = min(2, (n - 1) // 4)  # drop outliers: 2 from each end for n=15, 1 for n=5
    vals = vals[drop:len(vals) - drop]
    return sum(vals) / len(vals)


print("STAGE 1: keep the platform EMPTY")
for i in range(5, 0, -1):
    print("  zero in", i)
    time.sleep(1)
offset = average()
print("offset =", offset)

print("STAGE 2: place the 20 g weight NOW")
for i in range(10, 0, -1):
    print("  measuring in", i)
    time.sleep(1)
loaded = average()
scale = (loaded - offset) / KNOWN_G
print("loaded =", loaded, " scale =", scale, "counts/g")

try:
    APP_DIR = __file__[:__file__.rfind("/")] if "/" in __file__ else "."
except NameError:
    APP_DIR = "/sdcard/examples/34-Fruit_Kiosk"   # fallback if the IDE does not set __file__
with open(APP_DIR + "/hx711_scale.txt", "w") as f:
    f.write("%r %r" % (offset, scale))

print("STAGE 3: live grams (remove/replace the weight)")
t0 = time.ticks_ms()
while time.ticks_diff(time.ticks_ms(), t0) < 30000:
    g = (average(5) - offset) / scale
    print("%.1f g" % g)
print("END")
