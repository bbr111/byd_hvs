"""Const for BYD HVS Battery."""

DOMAIN = "byd_hvs"
DEFAULT_IP_ADDRESS = "192.168.16.254"
DEFAULT_PORT = 8080
DEFAULT_SCAN_INTERVAL = 600  # default Polling interval

# Number of consecutive failed polls after which all sensors become unavailable.
# The BMS occasionally returns an isolated "busy" response (Modbus exception
# 0x04) right after starting a measurement. Keeping the last complete values for
# such isolated failures avoids unnecessary outages, while a real outage still
# becomes visible after 3 consecutive failed polls (issue #66).
MAX_CONSECUTIVE_POLL_FAILURES = 3

SHOW_CELL_VOLTAGE = "show_cell_voltage"
SHOW_CELL_TEMPERATURE = "show_cell_temperature"
SHOW_MODULES = "show_modules"
SHOW_RESET_COUNTER = "show_reset_counter"
SHOW_TOWERS = "show_towers"
AGGREGATE_MODULES = "aggregate_modules"
