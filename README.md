# boiler-temp-sensors

This repo contains the code used by me to retrieve the current water temperature in the water heater (both of the water coming from the solar panels and the the water coming out from the water heater's tank.

The wiring is as follows (both sensors connected directly to the Raspberry Pi):
![Wiring diagram](boiler-temp-sensors.png)

Code:
The Python code and SystemD unit file of the service running in the Raspberry Pi Zero W v1.1 are in the `raspberry-pi` folder.

Good Luck!

## Setup

The Python service reads the two DS18B20 sensors directly from the Raspberry Pi's 1-Wire bus.

### Wiring (Raspberry Pi Zero W, 40-pin header)

Both sensors share one 1-Wire bus (each DS18B20 has a unique ID, so they can be wired in parallel):

| DS18B20 wire (both sensors)  | Raspberry Pi pin          |
|------------------------------|---------------------------|
| Red (VDD)                    | Pin 1 (3.3V)              |
| Black (GND)                  | Pin 6 (GND)               |
| Yellow/White (DATA)          | Pin 7 (GPIO4)             |

Plus ONE 4.7 kOhm resistor between DATA (pin 7) and 3.3V (pin 1). If the cables are long (several meters), 2.2-3.3 kOhm may work better.
Use 3.3V, NOT 5V. Do not use "parasite power" - connect VDD properly.

### Pi setup

1. Enable 1-Wire: add the line `dtoverlay=w1-gpio` to `/boot/firmware/config.txt` and reboot.
2. Verify the sensors are detected: `ls /sys/bus/w1/devices/` should show two `28-xxxxxxxxxxxx` entries.
3. Deploy the code and show the sensors with their temperatures: `python3 /opt/boiler-temp-sensors/raspberry-pi/boiler_temp_server.py --list`
4. Find out which ID is which: hold one sensor in your hand (or dip it in warm water) and run `--list` again - the one that got warmer is that sensor.
5. Create `/etc/default/boiler_sensor`:
   ```
   TOP_SENSOR_ID=28-xxxxxxxxxxxx
   BOTTOM_SENSOR_ID=28-yyyyyyyyyyyy
   ```
   (If it's missing, the service guesses by ID order and logs a warning - TOP and BOTTOM might be swapped.)
6. Install the unit and restart:
   ```
   sudo cp /opt/boiler-temp-sensors/raspberry-pi/boiler_sensor.service /etc/systemd/system/
   sudo systemctl daemon-reload && sudo systemctl enable --now boiler_sensor && sudo systemctl restart boiler_sensor
   ```
7. Test: `curl http://boiler-sensor.lan:8080/boiler_temp/current`

The endpoints and response format are unchanged. When there is no data, the endpoints return `-9999` (HTTP 200) as before.
