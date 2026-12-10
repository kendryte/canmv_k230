# Fruit Kiosk

A self-service fruit scale and checkout for the **CanMV K230** board. A camera identifies the fruit (apple, banana or orange) one at a time, a load cell weighs it, and the touch screen shows the price. Customers build a cart, scan a payment QR code and confirm payment. Every order is logged to the SD card.

## Physical setup

The kiosk is built in an acrylic box that measures **24 cm x 24 cm x 24 cm**.

- **Camera:** mounted on top of the box, in the middle, facing down at the scale.
- **K230 board:** placed on top of the box.
- **HX711 scale:** placed inside the box, in the center of the base.

<img src="https://www.kendryte.com/api/imagecdn/zh/sdk/canmv_k230_sdk/example/images/fruit_kiosk/full_setup.jpg" width="650" alt="Full setup"><br>
<em>Full setup: K230 board on top of the box, camera on the lid and the scale inside.</em>

<img src="https://www.kendryte.com/api/imagecdn/zh/sdk/canmv_k230_sdk/example/images/fruit_kiosk/Camera_placement.jpg" width="650" alt="Camera placement"><br>
<em>Camera placement on top of the box.</em>

<img src="https://www.kendryte.com/api/imagecdn/zh/sdk/canmv_k230_sdk/example/images/fruit_kiosk/hx711.jpg" width="650" alt="HX711 scale"><br>
<em>HX711 and 5 kg load cell between two acrylic plates. The fruit sits on top of the scale.</em>

## Features

| Feature            | What it does                                                                                              |
|--------------------|-----------------------------------------------------------------------------------------------------------|
| Fruit recognition  | YOLO11n detector running on the K230 KPU, 320x320 input                                                   |
| Weighing           | HX711 load cell amplifier read over two GPIO pins, with median filtering, a deadband and a stability timer |
| Price per gram     | Each fruit has its own price. The vendor edits prices on screen and they are saved on the SD card         |
| Cart               | Up to 5 items, removable. The next item is accepted only after the platform has been emptied              |
| QR payment         | Shows a static payment QR, the order number and the amount. The customer pays, then taps **I have paid**  |
| Vendor screen      | PIN-protected. Edit prices, view order count, revenue and the last 6 orders, and re-zero the scale        |
| Sleep mode         | After 60 s with no touch and nothing on the scale, the screen blanks and the AI model stops until touch or weight |

## Directory structure

**Project folder (on your PC)**

```
34-Fruit-Kiosk/
├── fruit_kiosk.py     # main application
├── hx711_cal.py       # standalone scale calibration script
├── hx711_scale.txt    # calibration result (offset and scale)
├── pay_qr.txt         # payment QR matrix (33x33, 0/1)
├── orders.csv         # order log (sample data from testing)
├── order_no.txt       # last order number used
└── README.md          # this file
```

**On the board** (the project folder and the detection model are part of the MicroPython image; the kiosk reads and writes its data files next to the script)

```
/sdcard/
└── examples/
    ├── kmodel/fruit_det_yolo11n_320.kmodel   # detection model (included in the image)
    └── 34-Fruit-Kiosk/
        ├── fruit_kiosk.py     # main application
        ├── hx711_cal.py       # calibration script
        ├── hx711_scale.txt    # written by hx711_cal.py, read at boot
        ├── pay_qr.txt         # payment QR
        ├── prices.txt         # created when the vendor saves a price
        ├── orders.csv         # appended on each paid order
        └── order_no.txt       # updated on each paid order
```

The data files are found relative to the script, so the folder can be moved. Run the two scripts on the board from the IDE, or save `fruit_kiosk.py` as `main.py` to start on boot.

## Files

| File               | Type      | Purpose                                                        |
|--------------------|-----------|----------------------------------------------------------------|
| `fruit_kiosk.py`   | Script    | Main application                                               |
| `hx711_cal.py`     | Script    | Scale calibration. Writes `hx711_scale.txt`                    |
| `hx711_scale.txt`  | Data file | `offset scale` (counts per gram), produced by calibration. The copy in this folder is a sample from the author's hardware. Regenerate it with `hx711_cal.py` |
| `orders.csv`       | Data file | Order log (the copy in this folder is sample data)             |
| `order_no.txt`     | Data file | Last order number used                                         |
| `prices.txt`       | Data file | Created on first price save, one `fruit price_per_g` per line  |
| `pay_qr.txt`       | Data file | Payment QR as a 0/1 text matrix (33x33)                        |

## Hardware requirements

- CanMV K230 board with camera and touch LCD. **This example is developed for the 800x480 LCD.** The touch coordinates are not rescaled, so other displays (for example an HDMI monitor) are not supported for touch input
- HX711 module and 5 kg load cell
- A known reference weight for calibration (set `KNOWN_G` in `hx711_cal.py`, default 20 g)

| HX711 pin | K230 GPIO | Header pin |
|:---------:|:---------:|:----------:|
| DT        | GPIO46    | 16         |
| SCK       | GPIO43    | 15         |
| VCC       | 3.3V      | 2          |
| GND       | GND       | 6          |

<img src="https://www.kendryte.com/api/imagecdn/zh/sdk/canmv_k230_sdk/example/images/fruit_kiosk/hx711_connection.jpg" width="850" alt="HX711 connection on the K230 board"><br>
<em>HX711 wires connected to the K230 header (highlighted in red).</em>

## Software requirements

- CanMV K230 MicroPython firmware that includes the `libs.PipeLine` and `libs.YOLO` helpers (from the CanMV examples)
- Fruit detection model at `/sdcard/examples/kmodel/fruit_det_yolo11n_320.kmodel` (included in the MicroPython image). The class order must be `apple, banana, orange`, matching `labels` in the code.

## Setup

1. **Calibrate the scale** by running `hx711_cal.py` on the board.
   - Stage 1: keep the platform empty (5 s countdown) to record the zero offset.
   - Stage 2: place the reference weight within 10 s. The script assumes 20 g. If you use a different weight, change `KNOWN_G`.
   - Stage 3: a 30 s live readout to check the result.
   - The result is saved to `hx711_scale.txt` in the script folder.
   - The `hx711_scale.txt` shipped in this folder is a **sample from the author's hardware**. You must run this calibration to overwrite it with your own values. A negative `scale` is normal: it only means the load cell is wired so that the reading drops when weight is added, and the conversion to grams is still correct.
2. **Add the payment QR**: `fruit_kiosk.py` expects `pay_qr.txt` in the script folder, with one row per line, where `1` is a black module. Without it, the pay screen shows "No QR image set". The QR is static, so the customer types the amount manually when paying. This is fine for a demo. A real deployment should use a dynamic QR that carries the amount.
3. **Edit the shop settings** at the top of `fruit_kiosk.py`:
   - `VENDOR_PIN` (default `"1234"`, **change it**)
   - `CURRENCY`
   - `DEFAULT_PRICE_PER_G`
   - `display_mode` (`"lcd"` or `"hdmi"`)
4. **Clear the sample data** (optional). The `orders.csv` and `order_no.txt` in this folder are test data. Delete them, or empty `orders.csv` and set `order_no.txt` to `0`, to start with a clean order history.
5. **Run** `fruit_kiosk.py` from the IDE, or save it as `main.py` to start on boot. Keep the platform **empty for the first 3 s** after start, because the kiosk zeroes the scale then.

## Usage

**Test setup**

The kiosk was tested with an apple, an orange and a banana.

<img src="https://www.kendryte.com/api/imagecdn/zh/sdk/canmv_k230_sdk/example/images/fruit_kiosk/fruits.jpg" width="650" alt="Test fruits"><br>
<em>Test objects: apple, orange and banana.</em>

The scale was calibrated with a 20 g weight.

<img src="https://www.kendryte.com/api/imagecdn/zh/sdk/canmv_k230_sdk/example/images/fruit_kiosk/20g_weight.jpg" width="650" alt="20 g calibration weight"><br>
<em>The 20 g weight used to calibrate the scale.</em>

<img src="https://www.kendryte.com/api/imagecdn/zh/sdk/canmv_k230_sdk/example/images/fruit_kiosk/placing_weight.jpg" width="650" alt="Placing the weight on the scale"><br>
<em>Placing the 20 g weight on the HX711 scale during calibration.</em>

<img src="https://www.kendryte.com/api/imagecdn/zh/sdk/canmv_k230_sdk/example/images/fruit_kiosk/placing_fruit.jpg" width="650" alt="Placing a fruit on the scale"><br>
<em>Testing by putting one fruit at a time on the scale.</em>

**Starting the kiosk**

1. Make sure the platform is **empty**.
2. Run `fruit_kiosk.py` from the IDE (or reboot the board if it is saved as `main.py`).
3. The console prints `Keep the platform EMPTY - zeroing in 3 s`, then `offset = ... scale = ...`. After that the camera view appears on the screen.

**Customer**

1. Put one fruit on the scale. The screen follows the fruit through these messages:

| On screen                      | Meaning                                                              |
|--------------------------------|----------------------------------------------------------------------|
| Place fruit on the scale       | Nothing detected and nothing on the scale                            |
| Put it on the scale            | The camera sees a fruit but the scale is empty                       |
| Show fruit to camera           | There is weight on the scale but no fruit is detected                |
| Weighing...                    | Fruit and weight found, waiting for the weight to settle (1 s)       |
| Fruit name, grams and price    | Ready. The **Add** button appears                                    |
| Added to cart / Remove it to weigh the next | The item was added. Take it off the scale before the next one |
| Please remove the fruit        | The fruit from a paid order is still on the scale                    |
| Cart full                      | The cart holds 5 items. Pay or remove an item                        |

2. Tap **Add**. Remove the fruit, then weigh the next one.
3. Tap **Cart** to review the order. Tap **X** next to an item to remove it, then tap **Pay**.
4. On the pay screen, scan the QR code, pay the amount shown with the order number as a note, then tap **I have paid**. **Back** returns to the cart.
5. The thank-you screen shows the order number. Tap it to dismiss, or wait 5 s.

If nobody touches the screen and nothing is on the scale for 60 s, the screen goes to sleep. Touch the screen or put something on the scale to wake it.

**Vendor**

1. Tap **Vendor** (top right) and enter the PIN, then tap **OK**. After 3 wrong PINs the PIN screen locks for 30 s.
2. In the vendor menu you can:
   - **Change a price:** tap a fruit, type the new price per gram on the keypad (use `.` for decimals), then tap **OK**. It is saved to `prices.txt`.
   - **See orders:** tap **Orders** to view the order count, total sales and the last 6 orders. Tap **Back** to return.
   - **Re-zero the scale:** take everything off the platform and tap **Zero scale**. The screen shows "Scale zeroed". Do this if the weight reads above 0 with nothing on the scale.
3. Tap **Done** to return to the main screen.

## Order log format

`orders.csv` has one line per order:

```
NNNN,YYYY-MM-DD HH:MM:SS,fruit:grams:price;fruit:grams:price,total
0008,2018-01-01 00:08:19,apple:157g:3.13;orange:101g:1.52;banana:52g:0.63,5.28
```

The sample timestamps read 2018-01-01, which means the board's clock was not set. Set the RTC if you need accurate times.

Amounts are summed as floating-point numbers (for the cart total and the vendor sales total), so tiny rounding errors can build up over many orders. For real money handling, store amounts as integer cents and divide by 100 only for display.

## Tuning

Constants at the top of `fruit_kiosk.py`:

| Constant                                 | Default       | Meaning                                                      |
|------------------------------------------|---------------|--------------------------------------------------------------|
| `MIN_WEIGHT_G`                           | 5             | Below this many grams the scale counts as empty              |
| `STABLE_MS`                              | 1000          | Weight must hold steady this long before a price shows       |
| `HOLD_MS`                                | 1500          | Keep the last detected fruit this long if a frame misses it  |
| `MAX_ITEMS`                              | 5             | Cart capacity                                                |
| `ORDER_ROWS`                             | 6             | Orders shown on the vendor order list                        |
| `MENU_TIMEOUT_MS`                        | 30000         | Any screen except main returns to main after this idle time  |
| `THANKS_MS`                              | 5000          | Thank-you screen duration                                    |
| `IDLE_SLEEP_MS`                          | 60000         | Idle time before the sleep screen                            |
| `PIN_MAX_FAILS` / `PIN_LOCK_MS`          | 3 / 30000     | Wrong PINs allowed, then lockout length                      |
| `confidence_threshold` / `nms_threshold` | 0.5 / 0.45    | Detector thresholds                                          |

---

# Architecture

## Overview

The whole kiosk is one script with a single cooperative main loop and no threads. Each loop iteration reads the camera, the scale and the touch panel, runs detection, updates the UI state machine and draws one frame.

```
+-------------+   +-------------+   +-------------+
|    Camera   |   |  Load cell  |   | Touch panel |
|   640x360   |   |   + HX711   |   |   800x480   |
+------+------+   +------+------+   +------+------+
       v                 v                 |
+-------------+   +-------------+          |
| YOLO11 (KPU)|   |Scale (grams)|          |
|  best fruit |   |median filter|          |
+------+------+   +------+------+          |
       +--------+--------+                 |
                v                          |
         +-------------+                   |
         |   Pricing   |                   |
         | grams x rate|                   |
         +------+------+                   |
                v                          v
         +------------------------------------------+
         |             UI state machine             |<-> SD card
         |   main / cart / pay / thanks / vendor    |    prices, orders
         +--------------------+---------------------+
                              v
                OSD overlay -> LCD / HDMI
```

## Components

### 1. HX711 driver (`read_raw`, `average`, `Scale`)

| Part               | Role                                                                                                   |
|--------------------|--------------------------------------------------------------------------------------------------------|
| `read_raw`         | Clocks out a 24-bit sample, adds a 25th pulse (channel A, gain 128) and sign-extends. Returns `None` on timeout |
| `average`          | Takes 15 samples, drops the 2 lowest and 2 highest, and averages the rest. Used for the startup zero and **Zero scale**. Raises an error if the sensor does not respond |
| `Scale.update()`   | Non-blocking: returns at once if no sample is ready. Converts `(raw - offset) / scale` to grams, takes the median of the last 10 samples, and moves the shown value only when it changes by at least 2 g. Values under 1 g snap to 0 |
| `Scale.stable()`   | True once the shown value has not changed for `STABLE_MS`                                              |

### 2. Detection pipeline

- `PipeLine` provides the camera frames (640x360 RGB888 planar) and the display and OSD overlay.
- `YOLO11` runs the `.kmodel` on the KPU at 320x320.
- The main loop takes the **highest-confidence** box as the fruit. If a frame has no detection, the last name is held for `HOLD_MS` to avoid flicker. The held name is dropped when nothing is on the scale and no fruit is seen.

### 3. Pricing and the Add gate

A price is offered (`ui.cur`) only when **all** of these hold:

| # | Condition                           |
|:-:|-------------------------------------|
| 1 | A fruit is detected                 |
| 2 | Weight is at least `MIN_WEIGHT_G`   |
| 3 | The weight is stable                |
| 4 | The scale is `armed`                |

`armed` goes false after an item is added and returns to true only when the platform is empty, which stops the same fruit being added twice.

Price is `grams * price_per_g[fruit]`, rounded to 0.01. The cart stores `(name, grams, price)`.

### 4. UI state machine (`UI` class)

Touch coordinates are laid out for 800x480 and scaled by `fx` / `fy` to the real display size. `tap()` dispatches on the current state.

```
+--------+     Cart      +--------+      Pay      +--------+  I have paid  +--------+
|  main  |-------------->|  cart  |-------------->|  pay   |-------------->| thanks |
+--------+               +--------+               +--------+               +--------+

+--------+    Vendor     +--------+  correct PIN  +--------+  tap a fruit  +--------+
|  main  |-------------->|  pin   |-------------->|  menu  |-------------->|  edit  |
+--------+               +--------+               +--------+               +--------+
```

| State    | What it shows                                                                  | Leaves by                                       |
|----------|--------------------------------------------------------------------------------|-------------------------------------------------|
| `main`   | Live camera with boxes, fruit name, weight, price, **Add**, **Cart**, **Vendor** | Cart, Vendor                                    |
| `cart`   | Item list with remove buttons, total, **Pay**                                  | Back to `main`, Pay to `pay`                    |
| `pay`    | QR code, order number, amount, **I have paid**                                 | Back to `cart`, I have paid to `thanks`         |
| `thanks` | Confirmation. Warns if the order could not be saved                            | Any tap, or `THANKS_MS`, to `main`              |
| `pin`    | Numeric keypad for the vendor PIN                                              | Correct PIN to `menu`, Cancel to `main`         |
| `menu`   | Per-fruit prices, **Orders**, **Zero scale**, **Done**                         | Fruit to `edit`, Orders to `orders`, Done to `main` |
| `edit`   | Keypad to enter a new price per gram                                           | OK or Cancel to `menu`                          |
| `orders` | Order count, revenue sum, last 6 orders                                        | Back to `menu`                                  |

In `main`, the frame is drawn by `yolo.draw_result`. In every other state, the UI draws a full black screen over the camera view. Any state except `main` returns to `main` after `MENU_TIMEOUT_MS` (30 s) without a tap, and the `thanks` screen after `THANKS_MS` (5 s).

### 5. Persistence (SD card)

| File           | Written when                  | Format                 |
|----------------|-------------------------------|------------------------|
| `prices.txt`   | Vendor saves a price          | `fruit price` per line |
| `orders.csv`   | Customer taps **I have paid** | Append-only CSV        |
| `order_no.txt` | Customer taps **I have paid** | Last number used       |

`append_order` updates the counter first, then writes the order line, so an order number is never reused. The order number is read from the counter when the customer opens the pay screen. If the order write fails, the thank-you screen shows a warning. `read_orders` scans the whole CSV each time the order list opens and skips malformed lines.

### 6. Power and idle handling

The main loop tracks `last_activity` (a touch, weight on the scale, or any non-main screen). After `IDLE_SLEEP_MS` it enters sleep. While asleep it draws a black screen once, skips detection, sleeps 100 ms per iteration and wakes on a touch or weight. The waking tap is not passed on to any button.

### 7. Startup and shutdown

1. Set up the HX711 pins via FPIOA.
2. Load the calibration file and prices, and open the touch panel.
3. Wait 3 s, then take the zero offset with an empty platform.
4. Check the model file exists, then create the pipeline and the YOLO model.
5. Enter the main loop.

On any exception, the traceback is printed. The `finally` block releases the YOLO model and the pipeline.
