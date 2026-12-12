import requests, re

def lister_parametres_icon_eu(cycle: str = "00") -> list:
    url = f"https://opendata.dwd.de/weather/nwp/icon-eu/grib/{cycle}/"
    html = requests.get(url, timeout=30).text
    return sorted(re.findall(r'href="([a-z0-9_.]+)/"', html))

print(lister_parametres_icon_eu("00"))