"""Beijing time-of-use policy for https://api-docs.deepseek.com/zh-cn/quick_start/pricing/."""

from datetime import datetime
from zoneinfo import ZoneInfo

BEIJING = ZoneInfo("Asia/Shanghai")

# State Council holiday periods, inclusive. Update with each year's published notice.
# https://www.beijing.gov.cn/zhengce/zhengcefagui/202511/t20251104_4258873.html
# https://www.gov.cn/zhengce/content/202611/content_7085101.htm
# Weekend make-up days are still off-peak under DeepSeek's Monday-Friday rule.
_HOLIDAYS = {
    2026: ((101, 103), (215, 223), (404, 406), (501, 505), (619, 621), (925, 927), (1001, 1007)),
    2027: ((101, 103), (205, 213), (403, 405), (501, 505), (609, 609), (915, 915), (1001, 1007)),
}


def is_peak(timestamp: float) -> bool:
    local = datetime.fromtimestamp(timestamp, BEIJING)
    if local.weekday() >= 5 or not (9 <= local.hour < 12 or 14 <= local.hour < 18):
        return False
    day = local.month * 100 + local.day
    return not any(start <= day <= end for start, end in _HOLIDAYS.get(local.year, ()))
