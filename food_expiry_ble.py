import time
import sys
try:
    import uselect as select
except ImportError:
    import select
try:
    import ujson as json
except ImportError:
    import json

MAX_FOODS = 30
DATA_FILE = 'foods.json'
BARCODE_FILE = 'barcodes.json'
foods = []
barcodes = {}

rtc_bus = None
led_green = None
led_yellow = None
led_red = None
buzzer = None
ack_button = None
current_level = 'off'
last_warning_signature = None
last_rtc_day = None
last_rtc_warn = False
button_raw = 1
button_stable = 1
button_last_change = 0
lcd = None
lcd_index = 0
lcd_last_switch = 0
lcd_last_signature = None
lcd_last_checked = 0

# ------- Date checking; real calendar-day arithmetic, including leap years -------
def valid_date(value):
    if not isinstance(value, str):
        return None
    date = value.strip().replace('-', '').replace('/', '').replace(' ', '')
    if len(date) != 8 or not date.isdigit():
        return None
    year = int(date[:4])
    month = int(date[4:6])
    day = int(date[6:8])
    if year < 2000 or year > 2099 or month < 1 or month > 12:
        return None
    leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
    days = (31, 29 if leap else 28, 31, 30, 31, 30,
            31, 31, 30, 31, 30, 31)
    if day < 1 or day > days[month - 1]:
        return None
    return date


def show_date(date):
    return date[:4] + '/' + date[4:6] + '/' + date[6:8]


def date_to_number(date):
    year = int(date[:4])
    month = int(date[4:6])
    day = int(date[6:8])
    y = year - 1
    count = 365 * y + y // 4 - y // 100 + y // 400
    mdays = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
    for i in range(month - 1):
        count += mdays[i]
    if month > 2 and year % 4 == 0 and (year % 100 != 0 or year % 400 == 0):
        count += 1
    return count + day

def days_remaining(expiry, today):
    return date_to_number(expiry) - date_to_number(today)


def stage_for(days):
    if days <= 0:
        return 'expired'
    if days <= 3:
        return 'red'
    if days <= 9:
        return 'yellow'
    return 'green'


def status_text(days):
    if days < 0:
        return '已過期 {} 天'.format(-days)
    if days == 0:
        return '今天到期'
    return '剩餘 {} 天'.format(days)


# ------- Barcode handling -------
def valid_barcode(value):
    """Common retail barcodes: EAN-8 / UPC-A / EAN-13 / ITF-14.
    Check format, not check digit, for easy simulation and demonstrations.
    """
    code = value.strip()
    if code.isdigit() and len(code) in (8, 12, 13, 14):
        return code
    return None

def save_barcodes():
    try:
        with open(BARCODE_FILE, 'w') as f:
            f.write(json.dumps(barcodes))
        print('已儲存 barcodes.json（{} 種商品）'.format(len(barcodes)))
        return True
    except OSError as err:
        print('條碼資料儲存失敗：', err)
        return False


def load_barcodes():
    global barcodes
    try:
        with open(BARCODE_FILE, 'r') as f:
            data = json.loads(f.read())
        if not isinstance(data, dict):
            raise ValueError('需要物件格式')
        verified = {}
        for code, name in data.items():
            if (isinstance(code, str) and valid_barcode(code) == code and
                    isinstance(name, str) and 1 <= len(name) <= 40):
                verified[code] = name
        barcodes = verified
        print('已載入 {} 種條碼對應商品'.format(len(barcodes)))
    except OSError:
        barcodes = {}
    except (ValueError, TypeError) as err:
        barcodes = {}
        print('條碼資料格式無效：', err)
    # Recover barcode names from any food records when barcodes.json is missing.
    changed = False
    for item in foods:
        code = item.get('barcode', '')
        if code and code not in barcodes:
            barcodes[code] = item['name']
            changed = True
    if changed:
        save_barcodes()

# ------- DS3231, outputs, ACK input -------
# OLED_SHARED_BUS_V1
_food_i2c = None

def food_i2c():
    global _food_i2c
    if _food_i2c is None:
        from machine import Pin, I2C
        _food_i2c = I2C(0, sda=Pin(21), scl=Pin(22), freq=50000)
        time.sleep_ms(1000)
    return _food_i2c


class FoodOLED:
    def __init__(self, bus):
        import framebuf
        self.bus = bus
        self.buffer = bytearray(1024)
        self.fb = framebuf.FrameBuffer(self.buffer, 128, 64, framebuf.MONO_VLSB)
        self.previous = None
        for value in (0xAE, 0xD5, 0x80, 0xA8, 0x3F, 0xD3, 0,
                      0x40, 0x8D, 0x14, 0x20, 2, 0xA1, 0xC8,
                      0xDA, 0x12, 0x81, 0x7F, 0xD9, 0xF1,
                      0xDB, 0x30, 0xA4, 0xA6):
            self.cmd(value)
        self.show()
        self.cmd(0xAF)

    def send(self, data):
        if self.bus.writeto(0x3C, data) != len(data):
            raise OSError('OLED incomplete I2C write')
        time.sleep_ms(30)

    def cmd(self, value):
        self.send(bytes([0, value]))

    def fill(self, value):
        self.fb.fill(value)

    def text(self, value, x, y):
        self.fb.text(value, x, y)

    def show(self):
        for page in range(8):
            start = page * 128
            end = start + 128
            if self.previous is not None and self.buffer[start:end] == self.previous[start:end]:
                continue
            self.cmd(0xB0 + page)
            self.cmd(0)
            self.cmd(0x10)
            for pos in range(start, end, 8):
                self.send(bytes([0x40]) + self.buffer[pos:pos+8])
        self.previous = bytes(self.buffer)


def setup_rtc():
    global rtc_bus
    try:
        bus = food_i2c()
        if 0x68 not in bus.scan():
            print('找不到 DS3231 RTC (0x68)，請檢查接線。')
            rtc_bus = None
            return False
        rtc_bus = bus
        print('DS3231 RTC DETECTED')
        return True
    except (OSError, ValueError, ImportError) as err:
        rtc_bus = None
        print('RTC 初始化失敗：', err)
        return False


def bcd_to_int(value):
    return (value >> 4) * 10 + (value & 15)

def read_external_rtc():
    if rtc_bus is None:
        return None
    try:
        if rtc_bus.readfrom_mem(0x68, 0x0F, 1)[0] & 128:
            return None
        data = rtc_bus.readfrom_mem(0x68, 0, 7)
        if len(data) < 7:
            return None
        second = bcd_to_int(data[0] & 0x7f)
        minute = bcd_to_int(data[1] & 0x7f)
        hour_reg = data[2]
        if hour_reg & 0x40:
            hour = bcd_to_int(hour_reg & 0x1f) % 12
            if hour_reg & 0x20:
                hour += 12
        else:
            hour = bcd_to_int(hour_reg & 0x3f)
        day = bcd_to_int(data[4] & 0x3f)
        month = bcd_to_int(data[5] & 0x1f)
        year = 2000 + bcd_to_int(data[6])
        if data[5] & 128 or not 2026 <= year <= 2099:
            return None
        date = '{:04d}{:02d}{:02d}'.format(year, month, day)
        if valid_date(date) is None or hour > 23 or minute > 59 or second > 59:
            return None
        return (date, hour, minute, second)
    except (OSError, ValueError, IndexError) as err:
        print('RTC 讀取錯誤：', err)
        return None

# NTP time synchronization status
ntp_synced = False

def read_ntp_time():
    if not ntp_synced:
        return None

    try:
        # Taiwan time = UTC + 8 hours
        now = time.localtime(time.time() + 8 * 3600)

        year = now[0]
        month = now[1]
        day = now[2]
        hour = now[3]
        minute = now[4]
        second = now[5]

        date = '{:04d}{:02d}{:02d}'.format(
            year, month, day
        )

        if valid_date(date) is None:
            return None

        return (date, hour, minute, second)

    except (OSError, ValueError) as err:
        print('NTP 時間讀取錯誤：', err)
        return None


# USB_CLOCK_FALLBACK_V1
_usb_clock_reported = False


def read_usb_clock():
    # Only trust the clock when explicitly synced in this launch session.
    if not globals().get('USB_CLOCK_LOCAL', False) or ntp_synced:
        return None
    try:
        from machine import RTC
        now = RTC().datetime()
        year, month, day = now[0], now[1], now[2]
        hour, minute, second = now[4], now[5], now[6]
        date = '{:04d}{:02d}{:02d}'.format(year, month, day)
        if not 2026 <= year <= 2099 or valid_date(date) is None:
            return None
        if not (0 <= hour < 24 and 0 <= minute < 60 and 0 <= second < 60):
            return None
        return (date, hour, minute, second)
    except (OSError, ValueError, IndexError, ImportError):
        return None


def read_rtc():
    global _usb_clock_reported
    current = read_ntp_time()
    if current is not None:
        return current
    current = read_external_rtc()
    if current is not None:
        return current
    current = read_usb_clock()
    if current is not None and not _usb_clock_reported:
        print('USB CLOCK OK:', current)
        _usb_clock_reported = True
    return current


def setup_ntp():
    global ntp_synced
    ntp_synced = False

    try:
        import network
        import ntptime
        from wifi_settings import SSID, PASSWORD

        wifi = network.WLAN(network.STA_IF)

        # Reset Wi-Fi
        wifi.active(False)
        time.sleep_ms(1000)

        wifi.active(True)
        time.sleep_ms(1000)

        print("Connecting to Wi-Fi...")

        if not wifi.isconnected():
            wifi.connect(SSID, PASSWORD)

            start = time.ticks_ms()

            while not wifi.isconnected():
                if time.ticks_diff(
                    time.ticks_ms(), start
                ) >= 15000:
                    break

                time.sleep_ms(500)

        if not wifi.isconnected():
            print("WIFI FAILED:", wifi.status())
            return False

        print("WIFI CONNECTED")

        # Synchronize UTC time
        ntptime.host = "pool.ntp.org"
        globals()['USB_CLOCK_LOCAL'] = False
        ntptime.settime()

        ntp_synced = True

        print("NTP SYNC OK")
        print("TAIWAN TIME:", read_ntp_time())

        return True

    except (OSError, ImportError, ValueError) as err:
        ntp_synced = False
        print("NTP SETUP FAILED:", err)
        return False


_rgb_pixels = None
_rgb_led_state = -1

def setup_outputs():
    global _rgb_pixels, _rgb_led_state, buzzer
    from machine import Pin, PWM
    try:
        import neopixel
        _rgb_pixels = neopixel.NeoPixel(Pin(26), 3)
        _rgb_led_state = -1
        set_lights(None)
        print('RGB LED READY')
    except (OSError, ValueError, ImportError) as err:
        _rgb_pixels = None
        print('RGB LED ERROR:', err)
    try:
        buzzer = PWM(Pin(14), freq=1000, duty=0)
        print('BUZZER READY')
    except (OSError, ValueError) as err:
        buzzer = None
        print('BUZZER ERROR:', err)


def setup_confirm_button():
    global ack_button, button_raw, button_stable, button_last_change
    try:
        from machine import Pin
        ack_button = Pin(5, Pin.IN, Pin.PULL_UP)
        button_raw = ack_button.value()
        button_stable = button_raw
        button_last_change = time.ticks_ms()
    except (OSError, ValueError, ImportError) as err:
        ack_button = None
        print('ACK 按鈕初始化失敗：', err)

def check_confirm_button(now_ms):
    global button_raw, button_stable, button_last_change
    if ack_button is None:
        return
    raw = ack_button.value()
    if raw != button_raw:
        button_raw = raw
        button_last_change = now_ms
    if raw != button_stable and time.ticks_diff(now_ms, button_last_change) >= 35:
        button_stable = raw
        if raw == 0:
            print('\n[ACK 按鈕已按下]')
            confirm_alerts()


def set_lights(level):
    global _rgb_led_state
    if _rgb_pixels is None or _rgb_led_state == level:
        return
    for i, (name, color) in enumerate((('red', (40,0,0)), ('yellow', (40,40,0)), ('green', (0,40,0)))):
        _rgb_pixels[i] = color if level in (name, 'expired') else (0,0,0)
    _rgb_pixels.write()
    _rgb_led_state = level


def stop_sound():
    if buzzer is not None:
        buzzer.duty(0)

_sound_needed = False
_alarm_cycle_start = None
ALARM_INTERVAL_MS = 18000000
ALARM_DURATION_MS = 1000
CONNECT_FLASH_MS = 50
_food_sound_start = None
_alarm_buzzer_on = False

_connect_flash_requested = False
_ble_flash_sent = False
_connect_flash_start = None

def alarm_sound_tick(now_ms):
    global _alarm_cycle_start, _connect_flash_requested, _connect_flash_start
    global _food_sound_start, _alarm_buzzer_on
    if not _sound_needed:
        _alarm_cycle_start = None
    elif _alarm_cycle_start is None:
        # Newly added red food does not immediately trigger a one-second beep.
        _alarm_cycle_start = now_ms
    elif time.ticks_diff(now_ms, _alarm_cycle_start) >= ALARM_INTERVAL_MS:
        if _ble_conn is None or _ble_authorized:
            _alarm_cycle_start = now_ms
            _food_sound_start = now_ms
    if _food_sound_start is not None and time.ticks_diff(now_ms, _food_sound_start) >= ALARM_DURATION_MS:
        _food_sound_start = None
    if _connect_flash_start is not None and time.ticks_diff(now_ms, _connect_flash_start) >= CONNECT_FLASH_MS:
        _connect_flash_start = None
        print('BLE SHORT BEEP END')
    if _connect_flash_requested:
        _connect_flash_requested = False
        _connect_flash_start = now_ms
        print('BLE SHORT BEEP START')
    want_sound = _food_sound_start is not None or _connect_flash_start is not None
    if want_sound != _alarm_buzzer_on:
        if buzzer is not None:
            buzzer.duty(128 if want_sound else 0)
        _alarm_buzzer_on = want_sound


def lcd_write4(value):
    base = value | LCD_LIGHT
    rtc_bus.writeto(LCD_ADDR, bytes((base | LCD_ENABLE,)))
    time.sleep_us(1)
    rtc_bus.writeto(LCD_ADDR, bytes((base & ~LCD_ENABLE,)))
    time.sleep_us(50)

def lcd_send(value, is_data):
    mode = LCD_RS if is_data else 0
    lcd_write4((value & 0xf0) | mode)
    lcd_write4(((value << 4) & 0xf0) | mode)


def lcd_command(value):
    lcd_send(value, False)
    if value in (0x01, 0x02):
        time.sleep_ms(2)


def lcd_initialize():
    time.sleep_ms(50)
    lcd_write4(0x30)
    time.sleep_ms(5)
    lcd_write4(0x30)
    time.sleep_ms(2)
    lcd_write4(0x30)
    time.sleep_ms(2)
    lcd_write4(0x20)
    lcd_command(0x28)
    lcd_command(0x08)
    lcd_command(0x01)
    lcd_command(0x06)
    lcd_command(0x0c)

def lcd_write_line(row, text):
    if row < 0 or row > 3:
        return
    safe_text = ''.join(ch if 32 <= ord(ch) <= 126 else '?' for ch in str(text))
    safe_text = safe_text[:20] + ' ' * (20 - len(safe_text[:20]))
    lcd_command(0x80 | LCD_ROWS[row])
    for ch in safe_text:
        lcd_send(ord(ch), True)



def lcd_show_lines(lines):
    if lcd is None:
        return

    lcd.fill(0)

    for row in range(4):
        text = lines[row] if row < len(lines) else ''
        safe_text = ''.join(
            ch if 32 <= ord(ch) <= 126 else '?'
            for ch in str(text)
        )
        lcd.text(safe_text[:16], 0, row * 16)

    lcd.show()



def setup_lcd():
    global lcd, lcd_index
    global lcd_last_switch, lcd_last_signature

    lcd = None

    try:
        bus = food_i2c()

        if 0x3C not in bus.scan():
            print('找不到 OLED (0x3C)')
            return False

        lcd = FoodOLED(bus)

        lcd_index = 0
        lcd_last_switch = time.ticks_ms()
        lcd_last_signature = None

        lcd_show_lines((
            'FOOD EXPIRY BOX',
            'OLED READY',
            'DATA VIA SERIAL',
            'DATE NOT SET'
        ))

        print('OLED 初始化成功')
        return True

    except (OSError, ValueError, ImportError) as err:
        lcd = None
        print('OLED 初始化失敗:', err)
        return False

def lcd_safe_name(name):
    name = str(name).strip()
    names = {'牛奶': 'MILK', '雞蛋': 'EGGS', '蘋果': 'APPLE', '玉米罐頭': 'CANNED CORN', '鮪魚罐頭': 'CANNED TUNA', '白飯': 'RICE', '麵': 'NOODLES', '麵條': 'NOODLES', '冬粉': 'GLASS NOODLES', '馬鈴薯': 'POTATO', '起司': 'CHEESE', '豆漿': 'SOY MILK', '高麗菜': 'CABBAGE', '蝦': 'SHRIMP', '吐司': 'TOAST', '麵包': 'BREAD', '優格': 'YOGURT', '香蕉': 'BANANA'}
    if name in names:
        return names[name]
    if name and all(32 <= ord(ch) <= 126 for ch in name):
        return name.upper()
    return 'NAME IN APP'


def lcd_alert_rows():
    rtc = read_ntp_time() or read_rtc()
    today = rtc[0] if rtc else None
    rows = []
    if today is not None:
        for i, item in enumerate(foods):
            days = days_remaining(item['expiry'], today)
            if stage_for(days) != 'green':
                rows.append((i, days))
        rows.sort(key=lambda row: (row[1], row[0]))
    return today, rows


def lcd_show_current(force=False):
    global lcd_index, lcd_last_signature
    if lcd is None:
        return
    today, rows = lcd_alert_rows()
    date_text = show_date(today) if today is not None else 'TIME NOT SET'
    if not foods:
        lines = ('FOOD EXPIRY BOX', 'NO FOODS YET', 'ADD VIA APP', date_text)
    elif today is None:
        lines = ('FOOD EXPIRY BOX', 'TIME NOT SET', 'CHECK CLOCK', '')
    elif not rows:
        lines = ('FOOD EXPIRY BOX', 'NO ALERTS', 'ALL FOOD OK', date_text)
    else:
        indices = [row[0] for row in rows]
        if lcd_index not in indices:
            lcd_index = indices[0]
        pos = indices.index(lcd_index)
        item = foods[lcd_index]
        remaining = rows[pos][1]
        if remaining < 0:
            bottom = 'LATE {}D EXPIRED'.format(-remaining)
        elif remaining == 0:
            bottom = 'DUE TODAY'
        elif stage_for(remaining) == 'red':
            bottom = 'LEFT 1D RED'
        else:
            bottom = 'LEFT {}D YELLOW'.format(remaining)
        name = lcd_safe_name(item['name'])
        shift = len(name)-16 if len(name)>16 and (time.ticks_ms()//2000)%2 else 0
        lines = ('FOOD {:02d}/{:02d}'.format(pos+1,len(rows)), name[shift:shift+16], 'EXP: '+show_date(item['expiry']), bottom)
    signature = tuple(lines)
    if not force and signature == lcd_last_signature:
        return
    try:
        lcd_show_lines(lines)
        lcd_last_signature = signature
    except OSError as err:
        print('OLED ERROR:', err)

def lcd_select(index):
    global lcd_index, lcd_last_switch
    lcd_index = index
    lcd_last_switch = time.ticks_ms()
    lcd_show_current(force=True)


def lcd_tick(now_ms):
    global lcd_index, lcd_last_switch, lcd_last_checked
    if lcd is None or time.ticks_diff(now_ms,lcd_last_checked)<200:
        return
    lcd_last_checked = now_ms
    if time.ticks_diff(now_ms,lcd_last_switch)>=5000:
        today, rows = lcd_alert_rows()
        indices = [row[0] for row in rows]
        if indices:
            lcd_index = indices[(indices.index(lcd_index)+1)%len(indices)] if lcd_index in indices else indices[0]
        lcd_last_switch = now_ms
    lcd_show_current()

# ------- Food storage -------
def save_foods():
    try:
        with open(DATA_FILE, 'w') as f:
            f.write(json.dumps(foods))
        print('已儲存 foods.json')
        return True
    except OSError as err:
        print('食品儲存失敗：', err)
        return False


def load_foods():
    global foods
    try:
        with open(DATA_FILE, 'r') as f:
            data = json.loads(f.read())
        if not isinstance(data, list):
            raise ValueError('應為食品清單')
        verified = []
        for item in data[:MAX_FOODS]:
            if not isinstance(item, dict):
                continue
            name = item.get('name', '')
            expiry = item.get('expiry', '')
            ack = item.get('ack', '')
            barcode = item.get('barcode', '')
            if (isinstance(name, str) and 1 <= len(name) <= 40 and
                    isinstance(expiry, str) and valid_date(expiry) == expiry):
                if not isinstance(barcode, str) or valid_barcode(barcode) != barcode:
                    barcode = ''
                verified.append({'name': name, 'expiry': expiry,
                                 'ack': ack if ack in ('yellow', 'red', 'expired') else '',
                                 'barcode': barcode})
        foods = verified
        print('已載入 {} 筆食品'.format(len(foods)))
    except OSError as err:
        foods = []
        print('無法讀取食品存檔：', err)
    except (ValueError, TypeError) as err:
        foods = []
        print('食品存檔格式無效：', err)

# ------- Alert priority and ACK behavior -------
def pending_alerts(today):
    waiting = []
    for i, item in enumerate(foods):
        days = days_remaining(item['expiry'], today)
        level = stage_for(days)
        if level in ('yellow', 'red', 'expired') and item.get('ack') != level:
            waiting.append((i, level, days))
    return waiting

def connection_alert_level(today):
    if today is None:
        return 'off'
    levels=[stage_for(days_remaining(x['expiry'],today)) for x in foods]
    if 'expired' in levels:
        return 'expired'
    if 'red' in levels:
        return 'red'
    return 'off'


def determine_level(today):
    if not foods or today is None:
        return 'off'
    waiting = pending_alerts(today)
    for level in ('expired', 'red', 'yellow'):
        if any(row[1] == level for row in waiting):
            return level
    if all(stage_for(days_remaining(x['expiry'], today)) == 'green' for x in foods):
        return 'green'
    return 'off'

_reminder_enabled = False
_reminder_reset_requested = False
_connection_alert_day = None
_auth_clock_pending = None
AUTH_CLOCK_WAIT_MS = 8000


def finish_auth_reminder():
    global _auth_clock_pending
    if _auth_clock_pending is None:
        return
    _auth_clock_pending = None
    if _ble_authorized and _ble_conn is not None:
        activate_connection_reminder()


def auth_clock_timeout_tick(now_ms):
    global _auth_clock_pending
    if _auth_clock_pending is None:
        return
    if not _ble_authorized or _ble_conn is None:
        _auth_clock_pending = None
    elif time.ticks_diff(now_ms, _auth_clock_pending) >= AUTH_CLOCK_WAIT_MS:
        finish_auth_reminder()


def display_reminder(level):
    global current_level
    current_level = level
    set_lights(level)
    print('LED REMINDER:', level)


def start_food_beep():
    global _food_sound_start, _alarm_cycle_start
    now = time.ticks_ms()
    _food_sound_start = now
    _alarm_cycle_start = now


def activate_connection_reminder():
    global _reminder_enabled, _connection_alert_day
    _reminder_enabled = True
    current = read_ntp_time() or read_rtc()
    if current is None:
        _connection_alert_day = None
        display_reminder('off')
        refresh_alerts(update_lcd=False)
        return
    _connection_alert_day = current[0]
    level = connection_alert_level(current[0])
    display_reminder(level)
    refresh_alerts(update_lcd=False)
    if level in ('red', 'expired'):
        start_food_beep()


def refresh_alerts(verbose=False, update_lcd=True):
    global last_rtc_day, last_rtc_warn, _sound_needed
    current = read_ntp_time() or read_rtc()
    if current is None:
        if not last_rtc_warn:
            print('DATE NOT READY')
            last_rtc_warn = True
    else:
        last_rtc_warn = False
        today = current[0]
        if today != last_rtc_day:
            print('系統日期：', show_date(today))
            last_rtc_day = today
    # Background monitoring never restores a manually cleared light.
    _sound_needed = (_reminder_enabled and current is not None and
        connection_alert_level(current[0]) in ('red', 'expired'))
    if verbose:
        print('目前燈號：', current_level)
    if update_lcd:
        lcd_show_current()

def show_foods():
    current = read_rtc()
    today = current[0] if current else None
    print('\n=== 食品清單：{} 筆 ==='.format(len(foods)))
    for i, item in enumerate(foods):
        detail = 'RTC 不可用'
        if today:
            days = days_remaining(item['expiry'], today)
            stage = stage_for(days)
            detail = status_text(days)
            if stage == 'expired':
                detail += '／到期，按 ACK 後移除'
            elif stage in ('yellow', 'red'):
                detail += '／' + ('已確認' if item.get('ack') == stage else '待確認')
            else:
                detail += '／安全'
        barcode = item.get('barcode', '')
        print('{}. {} | {} | {}{}'.format(
            i + 1, item['name'], show_date(item['expiry']), detail,
            ' | 條碼 ' + barcode if barcode else ''))
    if not foods:
        print('目前沒有食品')

def confirm_alerts():
    global _auth_clock_pending
    _auth_clock_pending = None
    current = read_ntp_time() or read_rtc()
    if current is None:
        print('DATE NOT READY')
        return None
    waiting = pending_alerts(current[0])
    if not waiting:
        display_reminder('off')
        return 0
    updated = [dict(item) for item in foods]
    for i, level, days in waiting:
        updated[i]['ack'] = level
    web_commit_foods(updated, max(0, min(lcd_index, len(updated)-1)), alerts_first=True)
    display_reminder('off')
    print('LED ACK:', len(waiting))
    return len(waiting)

# ------- USB web bridge, stage 3: read, add, edit and delete -------
_web_monitor_ticks = 0


def web_require_menu(data):
    if state != 'menu':
        raise ValueError('Finish or cancel local menu operation first')
    if not isinstance(data, dict):
        raise ValueError('Expected JSON object')


def web_name_expiry(data):
    name = data.get('name')
    expiry = data.get('expiry')
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 40:
        raise ValueError('Name must contain 1 to 40 characters')
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        raise ValueError('Invalid name character')
    if not isinstance(expiry, str) or valid_date(expiry) != expiry:
        raise ValueError('Use valid YYYYMMDD date')
    return name.strip(), expiry


def web_commit_foods(updated, selected_index, alerts_first=False):
    started = time.ticks_ms()
    global foods
    import os
    # Never overwrite an inventory that changed outside this running process.
    try:
        with open(DATA_FILE, 'r') as f:
            disk = json.loads(f.read())
    except OSError as err:
        if foods or not err.args or err.args[0] != 2:
            raise
        disk = []
    if disk != foods:
        raise ValueError('Disk inventory differs from memory; no write made')
    # Retain a verified one-operation backup and stage the new inventory.
    with open('foods.usb_before.json', 'w') as f:
        f.write(json.dumps(disk))
    with open('foods.usb_before.json', 'r') as f:
        if json.loads(f.read()) != disk:
            raise OSError('Backup verification failed')
    with open('foods.usb_pending.json', 'w') as f:
        f.write(json.dumps(updated))
    with open('foods.usb_pending.json', 'r') as f:
        if json.loads(f.read()) != updated:
            raise OSError('Temporary file verification failed')
    # Do not delete the existing file if replacement is unsupported.
    os.rename('foods.usb_pending.json', DATA_FILE)
    foods = updated
    with open(DATA_FILE, 'r') as f:
        if json.loads(f.read()) != foods:
            raise OSError('Write not confirmed; read inventory before retry')
    if alerts_first:
        saved_at = time.ticks_ms()
        refresh_alerts(update_lcd=False)
        refreshed_at = time.ticks_ms()
        lcd_select(selected_index)
        print('LED TIMING MS: SAVE', time.ticks_diff(saved_at, started), 'ALERT', time.ticks_diff(refreshed_at, saved_at), 'LCD', time.ticks_diff(time.ticks_ms(), refreshed_at))
    else:
        lcd_select(selected_index)
        refresh_alerts()


# BLE_BARCODE_V08
# Read existing mappings and recover from inventory if a previous mapping save failed.
def web_barcode_name(code):
    known = barcodes.get(code)
    if known is not None:
        return known
    for item in foods:
        if item.get('barcode') == code:
            return item['name']
    return None


def web_remember_barcode(code, name):
    import os
    if barcodes.get(code) == name:
        return
    updated = dict(barcodes)
    updated[code] = name
    with open('barcodes.pending.json', 'w') as f:
        f.write(json.dumps(updated))
    with open('barcodes.pending.json', 'r') as f:
        if json.loads(f.read()) != updated:
            raise OSError('Barcode temporary file verification failed')
    os.rename('barcodes.pending.json', BARCODE_FILE)
    with open(BARCODE_FILE, 'r') as f:
        if json.loads(f.read()) != updated:
            raise OSError('Barcode write not confirmed')
    barcodes[code] = name


def show_added_food_reminder(expiry):
    current = read_ntp_time() or read_rtc()
    if current is None:
        print('NEW FOOD: DATE NOT READY')
        return
    level = stage_for(days_remaining(expiry, current[0]))
    display_reminder(level)
    if level == 'expired':
        start_food_beep()


def web_add_food(data):
    web_require_menu(data)
    name, expiry = web_name_expiry(data)
    if data.get('qty'):
        raise ValueError('Quantity not supported')
    code = data.get('barcode', '')
    if not isinstance(code, str) or (code and valid_barcode(code) != code):
        raise ValueError('Invalid barcode')
    if code:
        known = web_barcode_name(code)
        if known is not None and name != known:
            raise ValueError('Barcode name differs; use saved name or local rename')
    if len(foods) >= MAX_FOODS:
        raise ValueError('Food limit reached')
    if any(x['name'] == name and x['expiry'] == expiry for x in foods):
        raise ValueError('Duplicate food and expiry; read inventory first')
    item = {'name': name, 'expiry': expiry, 'ack': '', 'barcode': code}
    web_commit_foods(foods + [item], len(foods))
    if code:
        web_remember_barcode(code, name)
    show_added_food_reminder(expiry)


def web_target(data):
    web_require_menu(data)
    index = data.get('index')
    expected = data.get('expected')
    # Zero-based index plus the exact record from the latest LIST result.
    # Reject stale or ambiguous selections rather than modify the wrong food.
    if type(index) is not int or not 0 <= index < len(foods):
        raise ValueError('Invalid index; read inventory first')
    if not isinstance(expected, dict) or foods[index] != expected:
        raise ValueError('Food changed; read inventory first')
    if sum(1 for item in foods if item == expected) != 1:
        raise ValueError('Ambiguous duplicate food; use local menu')
    return index, foods[index]


def web_edit_food(data):
    index, old = web_target(data)
    name, expiry = web_name_expiry(data)
    if 'barcode' in data or 'qty' in data:
        raise ValueError('Changing barcode or quantity is not supported')
    code = old.get('barcode', '')
    # Barcode names are shared across batches. Keep the existing local rename
    # workflow for those names until a two-file transaction is implemented.
    if code and name != old['name']:
        raise ValueError('Rename barcode-linked products using local menu')
    if name == old['name'] and expiry == old['expiry']:
        return
    if any(i != index and item['name'] == name and item['expiry'] == expiry
           for i, item in enumerate(foods)):
        raise ValueError('Duplicate food and expiry; read inventory first')
    updated = foods[:]
    updated[index] = {'name': name, 'expiry': expiry, 'ack': '', 'barcode': code}
    web_commit_foods(updated, index)


def web_delete_food(data):
    index, old = web_target(data)
    updated = foods[:index] + foods[index + 1:]
    # Preserve barcode-name mappings even when the final batch is deleted.
    web_commit_foods(updated, min(index, max(len(updated) - 1, 0)))


def web_usb_readonly(text):
    if not text.startswith('@WEB:'):
        return False
    command, _, body = text[5:].partition(' ')
    reply = {'success': True, 'command': command}
    try:
        if command == 'ADD':
            web_add_food(json.loads(body))
        elif command == 'EDIT':
            web_edit_food(json.loads(body))
        elif command == 'DELETE':
            web_delete_food(json.loads(body))
        elif command == 'LED_OFF' and not body:
            if confirm_alerts() is None:
                raise ValueError('DATE NOT READY')
        elif command not in ('PING', 'LIST') or body:
            raise ValueError('Unknown web command')
    except Exception as err:
        reply['success'] = False
        reply['error'] = str(err)
    reply['monitor_ticks'] = _web_monitor_ticks
    reply['running'] = running
    reply['menu_state'] = state
    reply['alert_level'] = current_level
    if command in ('LIST', 'ADD', 'EDIT', 'DELETE', 'LED_OFF'):
        reply['foods'] = foods
    print('\n@WEB_RESULT:' + json.dumps(reply))
    return True


# ------- Nonblocking Serial Monitor menu and barcode scan state machine -------
state = 'menu'
pending_name = ''
pending_index = -1
pending_barcode = ''
running = True


def menu():
    print('\n===== 食品到期提醒盒 2.0（自動監控中）=====')
    print('1. 新增食品')
    print('2. 查看所有食品')
    print('3. 修改食品')
    print('4. 刪除食品')
    print('0. 結束程式')
    print('請輸入 0～4，或 SCAN:條碼，按 Enter > ', end='')


def ask_index(text):
    try:
        index = int(text) - 1
        if 0 <= index < len(foods):
            return index
    except ValueError:
        pass
    print('請輸入清單中有效的編號')
    return None

def add_food(name, expiry, barcode=''):
    if len(foods) >= MAX_FOODS:
        print('已達 {} 筆食品上限，無法新增'.format(MAX_FOODS))
        return False
    foods.append({'name': name, 'expiry': expiry,
                  'ack': '', 'barcode': barcode})
    print('新增成功：{}，到期 {}'.format(name, show_date(expiry)))
    if barcode:
        # Keep mapping for next scan, even after expiration deletion.
        barcodes[barcode] = name
        save_barcodes()
    save_foods()
    lcd_select(len(foods) - 1)
    refresh_alerts()
    show_added_food_reminder(expiry)
    return True


def handle_scan(code):
    global state, pending_barcode, pending_name

    code = valid_barcode(code)
    if code is None:
        print('條碼格式不正確：請使用 8、12、13 或 14 位數字。')
        menu()
        return

    pending_barcode = code
    print('\n[模擬掃描成功] 條碼：', code)

    if code in barcodes:
        pending_name = barcodes[code]
        print('辨識到食品：', pending_name)
        print('1. 新增一包食品')
        print('2. 修改此條碼的商品名稱')
        print('X. 取消')
        state = 'scan_choice'
        print('請選擇 1 或 2 > ', end='')
    else:
        if len(foods) >= MAX_FOODS:
            print('已達 {} 筆食品上限'.format(MAX_FOODS))
            menu()
            return
        state = 'scan_name'
        print('第一次掃描此條碼，請輸入食品名稱（X 取消）> ', end='')


def process_line(text):
    global state, pending_name, pending_index, pending_barcode
    text = text.strip()
    if not text:
        return
    if web_usb_readonly(text):
        return
    if text.upper() == 'X' and state != 'menu':
        state = 'menu'
        pending_barcode = ''
        print('已取消本次操作。')
        menu()
        return

    if state == 'menu':
        if text[:5].upper() == 'SCAN:':
            handle_scan(text[5:])
        elif text == '1':
            if len(foods) >= MAX_FOODS:
                print('已達 {} 筆上限'.format(MAX_FOODS))
                menu()
            else:
                state = 'add_name'
                print('請輸入食品名稱（1～40字，X 取消）> ', end='')
        elif text == '2':
            show_foods()
            menu()
        elif text == '3':
            if not foods:
                print('沒有食品可修改')
                menu()
            else:
                show_foods()
                state = 'edit_index'
                print('要修改第幾筆？（X 取消）> ', end='')
        elif text == '4':
            if not foods:
                print('沒有食品可刪除')
                menu()
            else:
                show_foods()
                state = 'del_index'
                print('要刪除第幾筆？（X 取消）> ', end='')
        elif text == '0':
            running = False
            stop_sound()
            set_lights('off')
            print('已停止自動監控與警報。')

        else:
            print('請輸入 0～4 或 SCAN:條碼')
            menu()
        return

    if state == 'add_name':
        if not (1 <= len(text) <= 40):
            print('食品名稱需 1～40 字，請重輸 > ', end='')
        else:
            pending_name = text
            state = 'add_date'
            print('請輸入到期日 YYYYMMDD（X 取消）> ', end='')
    elif state == 'add_date':
        date = valid_date(text)
        if date is None:
            print('日期無效，請輸入 YYYYMMDD，例如 20261120 > ', end='')
        else:
            add_food(pending_name, date)
            state = 'menu'
            menu()
   
    elif state == 'scan_choice':
        if text == '1':
            if len(foods) >= MAX_FOODS:
                print('已達食品數量上限')
                state = 'menu'
                menu()
            else:
                state = 'scan_date'
                print('請輸入這一包的到期日 YYYYMMDD（X 取消）> ', end='')

        elif text == '2':
            state = 'scan_rename'
            print('請輸入正確的商品名稱（X 取消）> ', end='')

        else:
            print('請輸入 1、2 或 X > ', end='')

    elif state == 'scan_rename':
        if not (1 <= len(text) <= 40):
            print('商品名稱需 1～40 字，請重新輸入 > ', end='')
        else:
            old_name = barcodes[pending_barcode]
            new_name = text

            barcodes[pending_barcode] = new_name

            count = 0
            for item in foods:
                if item.get('barcode') == pending_barcode:
                    item['name'] = new_name
                    count += 1

            print('條碼商品名稱已更新：', old_name, '→', new_name)
            print('同步更新 {} 筆食品'.format(count))

            save_barcodes()
            save_foods()
            refresh_alerts()

            pending_barcode = ''
            state = 'menu'
            menu()

    elif state == 'scan_name':
        if not (1 <= len(text) <= 40):
            print('食品名稱需 1～40 字，請重輸 > ', end='')
        else:
            pending_name = text
            state = 'scan_date'
            print('請輸入這一包的到期日 YYYYMMDD（X 取消）> ', end='')

    elif state == 'scan_date':
        date = valid_date(text)
        if date is None:
            print('日期無效，請輸入 YYYYMMDD > ', end='')
        else:
            add_food(pending_name, date, pending_barcode)
            pending_barcode = ''
            state = 'menu'
            menu()

    elif state == 'edit_index':
        i = ask_index(text)
        if i is None:
            print('請重新輸入編號 > ', end='')
        else:
            pending_index = i
            state = 'edit_name'
            print('請輸入新的食品名稱（X 取消）> ', end='')

    elif state == 'edit_name':
        if not (1 <= len(text) <= 40):
            print('食品名稱需 1～40 字，請重輸 > ', end='')
        else:
            pending_name = text
            state = 'edit_date'
            print('請輸入新的到期日 YYYYMMDD（X 取消）> ', end='')

    elif state == 'edit_date':
        date = valid_date(text)
        if date is None:
            print('日期無效，請輸入 YYYYMMDD，例如 20261120 > ', end='')
        else:
            code = foods[pending_index].get('barcode', '')
            foods[pending_index] = {'name': pending_name, 'expiry': date,
                                    'ack': '', 'barcode': code}
            if code:
                # All batches of the same barcode refer to one product name.
                barcodes[code] = pending_name
                for item in foods:
                    if item.get('barcode') == code:
                        item['name'] = pending_name
                save_barcodes()
            print('修改成功，已重設此筆提醒確認狀態。')
            save_foods()
            lcd_select(pending_index)
            refresh_alerts()
            state = 'menu'
            menu()
    elif state == 'del_index':
        i = ask_index(text)
        if i is None:
            print('請重新輸入編號 > ', end='')

        else:
            item = foods.pop(i)
            print('已刪除食品：', item['name'])
            # Keep barcode mapping for later scans.
            save_foods()
            lcd_select(min(lcd_index, max(len(foods) - 1, 0)))
            refresh_alerts()
            state = 'menu'
            menu()
# ------- BLE bridge: phase 2, explicitly enabled CRUD test -------
# A temporary application key is an accidental-write guard, not encryption.
# Keep BLE_WRITE_KEY unset for read-only operation.
BLE_ENABLED = False
BLE_WRITE_KEY = ''
_ble_authorized = False
_ble_selected = None
_ble = None
_ble_read = None
_ble_rx = None
_ble_conn = None
_ble_pending = None
_ble_advertise = False
_ble_payload = None


def ble_irq(event, data):
    global _ble_stock_snapshot, _ble_stock_token
    global _ble_conn, _ble_pending, _ble_advertise
    global _ble_authorized, _ble_selected
    global _connect_flash_requested, _ble_flash_sent, _reminder_reset_requested
    if event == 1:  # central connect
        _ble_conn = data[0]
        _reminder_reset_requested = True
        _ble_flash_sent = False
        _ble_authorized = False
        _ble_stock_snapshot = None
        _ble_stock_token = None
        _ble_selected = None
        _ble_pending = None
        _ble_advertise = False
    elif event == 2 and data[0] == _ble_conn:  # central disconnect
        _ble_conn = None
        _ble_authorized = False
        _ble_stock_snapshot = None
        _ble_stock_token = None
        _ble_selected = None
        _ble_pending = None
        _ble_advertise = True
    elif event == 3 and data[0] == _ble_conn and data[1] == _ble_rx:
        # Copy input only. JSON and inventory handling run in the main loop.
        _ble_pending = (data[0], _ble.gatts_read(_ble_rx))


def setup_ble():
    global _ble, _ble_read, _ble_rx, _ble_conn, _ble_pending
    global _ble_payload, _ble_advertise, _ble_authorized, _ble_selected
    _ble_authorized = False
    _ble_selected = None
    if not BLE_ENABLED:
        return False
    try:
        import gc
        import bluetooth
        gc.collect()
        _ble = bluetooth.BLE()
        _ble.active(True)
        _ble.gap_advertise(None)
        service = bluetooth.UUID('12345678-1234-5678-1234-56789abcdef0')
        tx = (bluetooth.UUID('12345678-1234-5678-1234-56789abcdef1'),
              bluetooth.FLAG_READ)
        rx = (bluetooth.UUID('12345678-1234-5678-1234-56789abcdef2'),
              bluetooth.FLAG_WRITE)
        ((_ble_read, _ble_rx),) = _ble.gatts_register_services(((service, (tx, rx)),))
        _ble.gatts_set_buffer(_ble_read, 512)
        _ble.gatts_set_buffer(_ble_rx, 144)
        _ble.gatts_write(_ble_read, b'READY: AUTH or LIST' if ble_write_available() else b'READY: PING or LIST')
        _ble_conn = None
        _ble_pending = None
        _ble_advertise = False
        name = b'SmartFood-BLE'
        _ble_payload = b'\x02\x01\x06' + bytes([len(name)+1, 9]) + name
        _ble.irq(ble_irq)
        _ble.gap_advertise(250000, adv_data=_ble_payload)
        print('BLE READY: SmartFood-BLE (CRUD TEST)' if ble_write_available() else 'BLE READY: SmartFood-BLE (READ ONLY)')
        return True
    except Exception as err:
        print('BLE START FAILED:', err)
        stop_ble()
        return False


def ble_write_available():
    return (isinstance(BLE_WRITE_KEY, str) and
            8 <= len(BLE_WRITE_KEY) <= 12 and
            all(ch in '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz'
                for ch in BLE_WRITE_KEY))


def ble_target(index_text):
    # ITEM establishes a snapshot; web_target checks it against live inventory.
    i = int(index_text) - 1
    if _ble_selected is None or _ble_selected[0] != i:
        raise ValueError('Read ITEM first')
    return {'index': i, 'expected': _ble_selected[1]}


_ble_stock_snapshot = None
_ble_stock_token = None
_ble_stock_serial = 0

def ble_reply(raw):
    if raw.startswith(b'@'):
        tag = raw[:10]
        if len(tag) != 10 or tag[9:10] != b' ' or not all(48 <= c <= 57 or 97 <= c <= 102 for c in tag[1:9]):
            return b'ERR: INVALID REQUEST TAG'
        return tag + ble_reply_plain(raw[10:])
    return ble_reply_plain(raw)


def set_external_clock(body):
    parts=body.split()
    if len(parts)!=2:
        raise ValueError('INVALID CLOCK FORMAT')
    date,clock=parts
    if len(date)!=8 or len(clock)!=6 or not all('0'<=c<='9' for c in date+clock) or valid_date(date)!=date:
        raise ValueError('INVALID CLOCK DATE')
    year,month,day=int(date[:4]),int(date[4:6]),int(date[6:8])
    hour,minute,second=int(clock[:2]),int(clock[2:4]),int(clock[4:6])
    if not 2026<=year<=2099 or hour>23 or minute>59 or second>59:
        raise ValueError('INVALID CLOCK TIME')
    if rtc_bus is None and not setup_rtc():
        raise ValueError('RTC NOT FOUND')
    y=year-(month<3)
    weekday=divmod(y+y//4-y//100+y//400+(0,3,2,5,0,3,5,1,4,6,2,4)[month-1]+day+6,7)[1]+1
    values=(second,minute,hour,weekday,day,month,year-2000)
    rtc_bus.writeto_mem(0x68,0,bytes([(v//10)*16+divmod(v,10)[1] for v in values]))
    rtc_bus.writeto_mem(0x68,0x0f,bytes([rtc_bus.readfrom_mem(0x68,0x0f,1)[0]&127]))
    current=read_external_rtc()
    if current is None:
        raise ValueError('RTC VERIFY FAILED')
    delta=days_remaining(current[0],date)*86400+(current[1]-hour)*3600+(current[2]-minute)*60+current[3]-second
    if not 0<=delta<=3:
        raise ValueError('RTC VERIFY FAILED')
    print('BLE RTC SYNC OK:',current)


def ble_reply_plain(raw):
    global _ble_stock_snapshot, _ble_stock_token, _ble_stock_serial
    global _ble_authorized, _ble_selected, _auth_clock_pending
    # Commands run in the main loop, not in the BLE interrupt.
    try:
        if len(raw) >= 128:
            raise ValueError('Command too long')
        cmd = raw.decode('utf-8').strip()
        if cmd == 'PING':
            return b'PONG'
        if cmd == 'COUNT':
            return str(len(foods)).encode('utf-8')
        if cmd == 'LIST':
            _ble_selected = None
            result = json.dumps(foods).encode('utf-8')
            if len(result) > 480:
                return ('ERR: USE COUNT AND ITEM 1..' + str(len(foods))).encode('utf-8')
            return result
        if cmd.startswith('PAGE '):
            _ble_selected = None
            start = int(cmd[5:])
            if start == 1:
                _ble_stock_snapshot = [dict(x) for x in foods]
                _ble_stock_serial = (_ble_stock_serial + 1) & 0xffffffff
                _ble_stock_token = '{:08x}'.format(_ble_stock_serial)
            snapshot = _ble_stock_snapshot
            token = _ble_stock_token
            if snapshot is None or token is None or snapshot != foods:
                return b'ERR: INVENTORY CHANGED'
            total = len(snapshot)
            if not 1 <= start <= max(1, total):
                return b'ERR: INVALID PAGE'
            batch = []
            result = json.dumps({'start': start, 'total': total, 'items': batch, 'rev': token}).encode('utf-8')
            for item in snapshot[start-1:]:
                candidate = batch + [item]
                encoded = json.dumps({'start': start, 'total': total, 'items': candidate, 'rev': token}).encode('utf-8')
                if len(encoded) > 480:
                    break
                batch = candidate
                result = encoded
            if not batch and total:
                return b'ERR: ITEM TOO LONG FOR PAGE'
            return result
        if cmd.startswith('ITEM '):
            _ble_selected = None
            i = int(cmd[5:]) - 1
            if not 0 <= i < len(foods):
                return b'ERR: INVALID ITEM'
            result = json.dumps(foods[i]).encode('utf-8')
            if len(result) > 480:
                return b'ERR: ITEM TOO LONG'
            _ble_selected = (i, dict(foods[i]))
            return result
        op, _, body = cmd.partition(' ')
        if op == 'AUTH':
            _ble_selected = None
            was_authorized = _ble_authorized
            _ble_authorized = ble_write_available() and body == BLE_WRITE_KEY
            if _ble_authorized and not was_authorized:
                _auth_clock_pending = time.ticks_ms()
            elif not _ble_authorized:
                _auth_clock_pending = None
            return b'OK AUTH' if _ble_authorized else b'ERR: AUTH'
        if op not in ('ADD', 'EDIT', 'DELETE', 'LOOKUP', 'ADD_SCAN', 'LED_OFF', 'G', 'CLOCK'):
            return b'ERR: INVALID COMMAND'
        if not ble_write_available():
            return b'ERR: READ ONLY'
        if not _ble_authorized:
            return b'ERR: AUTH FIRST'
        if op == 'G':
            _ble_selected = None
            token, _, inner = body.partition(' ')
            action, _, args = inner.partition(' ')
            if action not in ('ADD', 'ADD_SCAN', 'EDIT', 'DELETE'):
                return b'ERR: INVALID GUARDED COMMAND'
            if _ble_stock_snapshot is None or token != _ble_stock_token or foods != _ble_stock_snapshot:
                return b'ERR: INVENTORY CHANGED; read LIST first'
            _ble_stock_snapshot = None
            _ble_stock_token = None
            if action in ('EDIT', 'DELETE'):
                i = int(args.split(' ', 1)[0]) - 1
                if not 0 <= i < len(foods):
                    return b'ERR: INVALID ITEM'
                _ble_selected = (i, dict(foods[i]))
            return ble_reply_plain(inner.encode('utf-8'))
        if op == 'CLOCK':
            _ble_selected = None
            try:
                set_external_clock(body)
                finish_auth_reminder()
                refresh_alerts(update_lcd=False)
                return b'OK CLOCK'
            except (OSError, ValueError) as err:
                finish_auth_reminder()
                return ('ERR: CLOCK '+str(err)).encode('utf-8')
        if op == 'LED_OFF':
            _ble_selected = None
            result = confirm_alerts()
            if result is None:
                return b'ERR: DATE NOT READY'
            return b'OK LED_OFF'
        if op == 'LOOKUP':
            _ble_selected = None
            code = valid_barcode(body)
            if code is None or code != body:
                raise ValueError('Invalid barcode')
            return json.dumps({'barcode': code, 'name': web_barcode_name(code)}).encode('utf-8')
        # Reuse the USB bridge validation, exact-record checks and verified save.
        # Clear selection after every mutation attempt. Read again before retrying.
        try:
            if op == 'ADD':
                expiry, _, name = body.partition(' ')
                web_add_food({'name': name, 'expiry': expiry})
            elif op == 'ADD_SCAN':
                code, _, rest = body.partition(' ')
                expiry, _, name = rest.partition(' ')
                if not code or valid_barcode(code) != code:
                    raise ValueError('Invalid barcode')
                web_add_food({'name': name, 'expiry': expiry, 'barcode': code})
            elif op == 'EDIT':
                index, _, rest = body.partition(' ')
                expiry, _, name = rest.partition(' ')
                target = ble_target(index)
                target.update({'name': name, 'expiry': expiry})
                web_edit_food(target)
            else:
                web_delete_food(ble_target(body))
        finally:
            _ble_selected = None
        return ('OK ' + op).encode('utf-8')
    except Exception as err:
        # A disk or display error might occur after commit; read back first.
        return ('ERR: ' + str(err) + '; read LIST before retry').encode('utf-8')[:480]


def ble_tick():
    global _ble_pending, _ble_advertise
    global _ble_flash_sent, _connect_flash_requested, _reminder_reset_requested
    global _connection_alert_day, _food_sound_start, _auth_clock_pending
    if _ble is None:
        return
    try:
        if _reminder_reset_requested:
            _reminder_reset_requested = False
            _connection_alert_day = None
            _auth_clock_pending = None
            _food_sound_start = None
            display_reminder('off')
        if _ble_advertise:
            _ble_advertise = False
            if _ble_conn is None:
                _ble.gatts_write(_ble_read, b'READY: AUTH or LIST' if ble_write_available() else b'READY: PING or LIST')
                _ble.gap_advertise(250000, adv_data=_ble_payload)
                print('BLE ADVERTISING AGAIN')
        pending = _ble_pending
        if pending is None:
            return
        _ble_pending = None
        conn, raw = pending
        if conn != _ble_conn:
            return
        reply = ble_reply(raw)
        if conn == _ble_conn:
            _ble.gatts_write(_ble_read, reply)
            if raw.strip().upper() == b'PING' and reply == b'PONG' and not _ble_flash_sent:
                _ble_flash_sent = True
                _connect_flash_requested = True
                print('BLE PING FLASH')
                alarm_sound_tick(time.ticks_ms())
            print('BLE REQUEST:', b'AUTH [hidden]' if b'AUTH' in raw.upper() else raw, 'REPLY:', reply)
    except Exception as err:
        print('BLE ERROR:', err)


def stop_ble():
    global _ble, _ble_conn, _ble_pending, _ble_advertise
    global _ble_authorized, _ble_selected
    _ble_authorized = False
    _ble_selected = None
    if _ble is not None:
        try:
            _ble.irq(None)
        except Exception:
            pass
        try:
            _ble.gap_advertise(None)
        except Exception:
            pass
        try:
            _ble.active(False)
        except Exception as err:
            print('BLE STOP:', err)
    _ble = None
    _ble_conn = None
    _ble_pending = None
    _ble_advertise = False


def _main_loop():
    global running, _web_monitor_ticks
    _web_monitor_ticks = 0
    print('\n=== 宿舍智慧食品到期提醒盒 2.0：條碼模擬版 ===')
    setup_ble()
    setup_rtc()
    setup_outputs()
    setup_lcd()
    load_foods()
    load_barcodes()
    display_reminder('off')
    if not globals().get('USB_CLOCK_LOCAL', False) and not BLE_ENABLED:
        setup_ntp()
    else:
        print('USB/BLE MODE: Wi-Fi skipped')
    refresh_alerts()
    menu()
    poll = select.poll()
    poll.register(sys.stdin, select.POLLIN)
    buffer = ''
    discard_line = False
    last_check = time.ticks_ms()
    running = True
    while running:
        now = time.ticks_ms()
        alarm_sound_tick(now)
        if _connect_flash_start is None:
            if time.ticks_diff(now, last_check) >= 1000:
                last_check = now
                refresh_alerts()
                _web_monitor_ticks += 1
            lcd_tick(time.ticks_ms())
        ble_tick()
        auth_clock_timeout_tick(time.ticks_ms())
        if poll.poll(20):
            for i in range(64):
                if i > 0 and not poll.poll(0):
                    break
                ch = sys.stdin.read(1)
                if ch in ('\n', '\r'):
                    print()
                    line = buffer
                    buffer = ''
                    if not discard_line and line:
                        process_line(line)
                    discard_line = False
                elif discard_line:
                    continue
                elif ch in ('\b', '\x7f'):
                    if buffer:
                        buffer = buffer[:-1]
                        sys.stdout.write('\b \b')
                elif ch:
                    limit = 512 if buffer.startswith('@WEB:') else 160
                    if len(buffer) < limit:
                        buffer += ch
                        sys.stdout.write(ch)
                    else:
                        print('\n輸入過長，請重新輸入')
                        buffer = ''
                        discard_line = True
    stop_sound()
    set_lights('off')


def main():
    try:
        _main_loop()
    finally:
        stop_ble()
        stop_sound()
        set_lights('off')


if __name__ == '__main__':
    main()
