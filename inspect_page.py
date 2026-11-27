from bs4 import BeautifulSoup

with open("page1.html", "r", encoding="utf-8") as f:
    html = f.read()

soup = BeautifulSoup(html, "html.parser")

# Print the page title
print("Page title:", soup.title.text.strip() if soup.title else "No title")

# Print all links containing house-related URLs
print("\nPossible listing links:")

for link in soup.find_all("a", href=True):
    href = link["href"]

    if "property" in href.lower() or "house" in href.lower():
        print(href)