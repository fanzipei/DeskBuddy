cmake_minimum_required(VERSION 3.16)
set(EXTRA_COMPONENT_DIRS "${CMAKE_CURRENT_LIST_DIR}/../device/components/u8g2"
    "${CMAKE_CURRENT_LIST_DIR}/../touch349/device/components")
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(desk_companion_touch349)
