import requests


def get_pro():
    url = 'http://127.0.0.1:8000/api/proxies/next'
    response = requests.get(url).json()
    print(response)
    return response['proxy_url']


for i in range(15):
    proxy = get_pro()
    proxy_url = {'http': proxy, 'https': proxy}
    resp = requests.get("https://api.ipify.org?format=json", proxies=proxy_url, timeout=10)
    print(f"出口 IP: {resp.text}")
