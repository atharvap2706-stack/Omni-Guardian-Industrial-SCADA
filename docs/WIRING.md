# Hardware Wiring Guide

> Always disconnect USB power and remove the motor battery pack before changing jumper wires or tightening screw terminals.

![ESP32 Wiring and Pinout Diagram](../media/diagrams/wiring_diagram.svg)

## Complete ESP32 DevKit V1 Pin Map

| Component | Module Pin | ESP32 Pin / Bus | Beginner Tip |
| :--- | :--- | :--- | :--- |
| **L298N Motor Driver (Ch. B)** | `IN3` | `D27` (PWM) | Controls motor speed (`1000 Hz` PWM) |
| | `IN4` | `D14` (DIR) | Held `LOW` for steady forward direction |
| | `ENB` | **Jumper ON** | If this cap falls off, Channel B will not spin |
| | `OUT3` / `OUT4` | DC Motor leads | Clamp bare copper wire, not plastic insulation |
| | `VCC` / `GND` | Battery `+` / Common `GND` | Battery `+` passes through the INA219 shunt first |
| **MPU6050 (GY-521)** | `SDA` / `SCL` | `D21` / `D22` | `I2C 0x68`, `100 kHz`, `±8g`, internal die temp |
| **INA219** | `SDA` / `SCL` | `D21` / `D22` | `I2C 0x40`, `0.1 Ω` shunt (`VIN+` battery, `VIN-` L298N `VCC`) |
| **SSD1306 OLED (128×64)** | `SDA` / `SCL` | `D21` / `D22` | `I2C 0x3C` (shares `D21`/`D22` with MPU6050 & INA219) |
| **IR Optical Speed Sensor** | `OUT` | `D32` | Falling-edge IRQ (`PULL_UP` enabled in software) |
| **Piezo Buzzer** | `+` / `-` | `D25` / `GND` | `2000 Hz` PWM alert tone |
| **RGB Status LED** | `R` / `G` / `B` | `D26` / `D33` / `D13` | Add 220–330 Ω resistors; set `RGB_ACTIVE_LOW = True` if common-anode |
| **MicroSD SPI2 Adapter** | `SCK` / `MOSI` / `MISO` / `CS` | `D18` / `D23` / `D19` / `D5` | Use a FAT32-formatted MicroSD card |

## Common-Ground Rule (Most Important Check!)
Tie **Battery `-`**, **L298N `GND`**, and **ESP32 `GND`** firmly together. A missing or loose common-ground wire is the #1 reason a motor fails to spin or sensor values jump erratically.
