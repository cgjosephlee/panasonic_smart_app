BASE_URL = "https://ems2.panasonic.com.tw/api"
APP_TOKEN = "D8CBFF4C-2824-4342-B22D-189166FEF503"
USER_AGENT = "okhttp/4.9.1"

SECONDS_BETWEEN_REQUEST = 2
REQUEST_TIMEOUT = 20

EXCEPTION_COMMAND_NOT_FOUND = "無法透過CommandId取得Commmand"
EXCEPTION_DEVICE_OFFLINE = "deviceOffline"
EXCEPTION_DEVICE_NOT_RESPONDING = "deviceNoResponse"
EXCEPTION_DEVICE_JP_INFO = "503:DeviceJPInfo:aStatusCode"
EXCEPTION_DEVICE_JP_FAILED = ":DeviceJPInfo:GetCommandTransResult failed"
EXCEPTION_TOKEN_EXPIRED = "無法依據您的CPToken,auth取得相關資料"
EXCEPTION_INVALID_REFRESH_TOKEN = "無效RefreshToken"
EXCEPTION_CPTOKEN_EXPIRED = "此CPToken已經逾時"
EXCEPTION_REACH_RATE_LIMIT = "系統檢測您當前超量使用"

DEHUMIDIFIER_COMMANDTYPES_PARAMETERS_XLATE_LOOKUP = [
  { "type": "0x00", "name": "Power", "parameters": [
      [ "Off", 0 ],
      [ "On", 1 ],
    ],
  },
  { "type": "0x01", "name": "Mode", "parameters": [
      [ "Continuous dehumidification",  0 ],
      [ "Automatic dehumidification",   1 ],
      [ "Anti-mildew",                  2 ],
      [ "Fan mode",                     3 ],
      [ "ECONAVI",                      4 ],
      [ "Keep dry",                     5 ],
      [ "Target humidity",              6 ],
      [ "Air purification",             7 ],
      [ "AI comfort",                   8 ],
      [ "Energy saving",                9 ],
      [ "Quick dehumidification",         10 ],
      [ "Silent dehumidification",      11 ],
      [ "Shoe drying",                  12 ],
    ],
  },
  { "type": "0x02", "name": "Off timer", "parameters": [], },
  { "type": "0x04", "name": "Target humidity", "parameters": [
      [ "40%", 0 ],
      [ "45%", 1 ],
      [ "50%", 2 ],
      [ "55%", 3 ],
      [ "60%", 4 ],
      [ "65%", 5 ],
      [ "70%", 6 ],
    ],
  },
  { "type": "0x09", "name": "Swing", "parameters": [
      [ "Fixed",    0 ],
      [ "Downward", 1 ],
      [ "Upward",   2 ],
      [ "Swing",    3 ],
    ],
  },
  { "type": "0x0d", "name": "nanoe", "parameters": [
      [ "Off", 0 ],
      [ "On",  1 ],
    ],
  },
  { "type": "0x0e", "name": "Fan speed", "parameters": [
      [ "Auto",   0 ],
      [ "Silent", "靜音" ],
      [ "Normal", "標準" ],
      [ "High",   "急速" ],
    ],
  },
  { "type": "0x18", "name": "Buzzer", "parameters": [
      [ "On",   0 ],
      [ "Off",  1 ],
    ],
  },
  { "type": "0x55", "name": "On timer", "parameters": [], },
  { "type": "0x59", "name": "Mildew prevention", "parameters": [
      [ "Off",  0 ],
      [ "On",   1 ],
    ],
  },
]

LOCAL_PORT = 57223
LOCAL_CONTROL_PATH = "/SmartHome/Control"
LOCAL_DEVICE_XML_PATH = "/device.xml"
LOCAL_SOAP_SERVICE = "urn:schemas-upnp-org:service:SwitchPower:1"

LOCAL_SSDP_ADDRESS = "239.255.255.250"
LOCAL_SSDP_PORT = 1900
LOCAL_SSDP_SEARCH_TARGETS = (
    "urn:schemas-upnp-org:service:SwitchPower:1",
    "urn:schemas-upnp-org:device:airconditonDevice:1",
)
LOCAL_SSDP_MARKERS = ("switchpower", "57223", "airconditon", "panasonic")
LOCAL_SSDP_TIMEOUT = 3.0

LOCAL_REQUEST_TIMEOUT = 5.0
LOCAL_PORT_PROBE_TIMEOUT = 3.0
LOCAL_REDISCOVER_INTERVAL = 30 * 60
LOCAL_REDISCOVER_COOLDOWN = 60

LOCAL_SUPPORTED_DEVICE_TYPES = frozenset({1, 4, 8, 14})

TAISEIA_TYPE_REGISTER = 0x00
TAISEIA_REG_ALL_STATES = 0x08
TAISEIA_UNSUPPORTED_SERVICE = 0x7F
TAISEIA_INVALID_VALUE = 0xFFFF

