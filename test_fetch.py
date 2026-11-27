import requests

url = "https://www.property.co.zw/houses-for-sale"
headers = {"User-Agent": "Mozilla/5.0 (student research project)"}

response = requests.get(url, headers=headers, timeout=30)

print("Status code:", response.status_code)
print("Length of HTML:", len(response.text))

with open("page1.html", "w", encoding="utf-8") as f:
    f.write(response.text)