from bs4 import BeautifulSoup

with open("page1.html", "r", encoding="utf-8") as f:
    html = f.read()

soup = BeautifulSoup(html, "html.parser")

cards = soup.select(".ResultCardItem")

print("Cards detected:", len(cards))

for i, card in enumerate(cards, start=1):

    # Listing ID
    listing_id = card.get("id")

    # Listing URL
    carousel = card.select_one("[data-href]")
    listing_url = carousel.get("data-href") if carousel else None

    # Title
    title_element = card.select_one("h2")
    title = title_element.get_text(strip=True) if title_element else None

    # Price
    price_element = card.select_one(".result-price")
    price = price_element.get_text(" ", strip=True) if price_element else None

    # Location (we will validate this selector)
    location_element = card.select_one(
        ".result-details-container .text-graypurpledark"
    )
    location = (
        location_element.get_text(" ", strip=True)
        if location_element else None
    )

    # Property features
    bedrooms_element = card.select_one(".bed")
    bathrooms_element = card.select_one(".bath")
    building_element = card.select_one(".building-area")
    land_element = card.select_one(".land-size")

    bedrooms = bedrooms_element.get_text(strip=True) if bedrooms_element else None
    bathrooms = bathrooms_element.get_text(strip=True) if bathrooms_element else None
    building_area = building_element.get_text(" ", strip=True) if building_element else None
    land_area = land_element.get_text(" ", strip=True) if land_element else None

    print(f"\n--- Listing {i} ---")
    print("ID:", listing_id)
    print("URL:", listing_url)
    print("Title:", title)
    print("Price:", price)
    print("Location:", location)
    print("Bedrooms:", bedrooms)
    print("Bathrooms:", bathrooms)
    print("Building area:", building_area)
    print("Land area:", land_area)