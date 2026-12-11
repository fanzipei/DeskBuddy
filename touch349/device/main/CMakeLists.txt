idf_component_register(SRCS "main.cpp" "ble_link.c" "font_cn22.c"
    REQUIRES i2c_bsp lcd_bl_pwm_bsp espressif__esp_io_expander_tca9554 bt nvs_flash esp_timer
    INCLUDE_DIRS ".")
