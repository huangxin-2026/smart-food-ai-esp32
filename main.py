import gc, bluetooth
gc.collect()
bt = bluetooth.BLE()
bt.active(True)
import food_expiry_ble as app
app.BLE_ENABLED = True
app.USB_CLOCK_LOCAL = True
app.BLE_WRITE_KEY = ''
app.main()
