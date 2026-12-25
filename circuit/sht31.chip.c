#include "wokwi-api.h"
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <math.h>
#include <stdbool.h>

typedef struct {
  uint32_t temp_attr;
  uint32_t hum_attr;
  uint8_t cmd_buf[2];
  uint8_t cmd_len;
  uint8_t tx_buf[6];
  uint8_t tx_len;
  uint8_t tx_idx;
} chip_state_t;

// Sensirion CRC-8 (polynomial 0x31, initial value 0xFF)
static uint8_t sht31_crc8(uint8_t b0, uint8_t b1) {
  uint8_t crc = 0xFF;
  uint8_t bytes[2] = { b0, b1 };
  for (int i = 0; i < 2; i++) {
    crc ^= bytes[i];
    for (int bit = 0; bit < 8; bit++) {
      if (crc & 0x80) crc = (uint8_t)((crc << 1) ^ 0x31);
      else crc = (uint8_t)(crc << 1);
    }
  }
  return crc;
}

static void prepare_measurement(chip_state_t *chip) {
  float t = attr_read_float(chip->temp_attr);
  float h = attr_read_float(chip->hum_attr);
  if (isnan(t)) t = 22.0f;
  if (isnan(h)) h = 45.0f;
  if (t < -45.0f) t = -45.0f;
  if (t > 130.0f) t = 130.0f;
  if (h < 0.0f)   h = 0.0f;
  if (h > 100.0f) h = 100.0f;

  uint16_t raw_t = (uint16_t)(((t + 45.0f) * 65535.0f / 175.0f) + 0.5f);
  uint16_t raw_h = (uint16_t)((h * 65535.0f / 100.0f) + 0.5f);

  chip->tx_buf[0] = (uint8_t)(raw_t >> 8);
  chip->tx_buf[1] = (uint8_t)(raw_t & 0xFF);
  chip->tx_buf[2] = sht31_crc8(chip->tx_buf[0], chip->tx_buf[1]);
  chip->tx_buf[3] = (uint8_t)(raw_h >> 8);
  chip->tx_buf[4] = (uint8_t)(raw_h & 0xFF);
  chip->tx_buf[5] = sht31_crc8(chip->tx_buf[3], chip->tx_buf[4]);
  chip->tx_len = 6;
  chip->tx_idx = 0;
}

static void prepare_status(chip_state_t *chip) {
  chip->tx_buf[0] = 0x00;
  chip->tx_buf[1] = 0x00;
  chip->tx_buf[2] = sht31_crc8(0x00, 0x00);
  chip->tx_len = 3;
  chip->tx_idx = 0;
}

static bool on_i2c_connect(void *user_data, uint32_t address, bool read) {
  chip_state_t *chip = (chip_state_t *)user_data;
  (void)address;
  if (!read) {
    chip->cmd_len = 0;
  } else {
    if (chip->tx_len == 0) prepare_measurement(chip);
    chip->tx_idx = 0;
  }
  return true;
}

static bool on_i2c_write(void *user_data, uint8_t data) {
  chip_state_t *chip = (chip_state_t *)user_data;
  if (chip->cmd_len < 2) {
    chip->cmd_buf[chip->cmd_len++] = data;
  }
  if (chip->cmd_len == 2) {
    uint16_t cmd = ((uint16_t)chip->cmd_buf[0] << 8) | chip->cmd_buf[1];
    chip->cmd_len = 0;
    if (cmd == 0x2400 || cmd == 0x2C06 || cmd == 0x240B ||
        cmd == 0x2C0D || cmd == 0x2416 || cmd == 0x2C10) {
      prepare_measurement(chip);
    } else if (cmd == 0xF32D) {
      prepare_status(chip);
    }
  }
  return true;
}

static uint8_t on_i2c_read(void *user_data) {
  chip_state_t *chip = (chip_state_t *)user_data;
  if (chip->tx_idx < chip->tx_len) {
    return chip->tx_buf[chip->tx_idx++];
  }
  return 0xFF;
}

static void on_i2c_disconnect(void *user_data) {
  (void)user_data;
}

void chip_init(void) {
  chip_state_t *chip = calloc(1, sizeof(chip_state_t));
  if (!chip) {
    printf("SHT31 chip ERR: calloc failed\n");
    return;
  }

  uint32_t addr_attr = attr_init("i2cAddr", 0x44);
  uint32_t addr = attr_read(addr_attr);
  if (addr == 0) addr = 0x44;

  chip->temp_attr = attr_init_float("temperature", 22.0f);
  chip->hum_attr  = attr_init_float("humidity", 45.0f);

  i2c_config_t i2c_config = {
    .address = addr,
    .scl = pin_init("SCL", INPUT_PULLUP),
    .sda = pin_init("SDA", INPUT_PULLUP),
    .connect = on_i2c_connect,
    .read = on_i2c_read,
    .write = on_i2c_write,
    .disconnect = on_i2c_disconnect,
    .user_data = chip
  };
  i2c_init(&i2c_config);

  printf("SHT31 chip ready at 0x%02lX\n", (unsigned long)addr);
}
