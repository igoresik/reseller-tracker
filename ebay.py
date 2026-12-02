import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, unquote, urlencode, urlparse

import requests

AUTH_URL = "https://auth.ebay.com/oauth2/authorize"
TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"
TRADING_URL = "https://api.ebay.com/ws/api.dll"
ORDERS_URL = "https://api.ebay.com/sell/fulfillment/v1/order"
SCOPES = (
    "https://api.ebay.com/oauth/api_scope"
    " https://api.ebay.com/oauth/api_scope/sell.fulfillment.readonly"
)
ORDER_DAYS = 90  # only recent orders; each Refresh used to page through every order ever
MAX_ORDERS = 200
NS = {"e": "urn:ebay:apis:eBLBaseComponents"}


def consent_url(client_id, runame):
    query = {"client_id": client_id, "redirect_uri": runame, "response_type": "code", "scope": SCOPES}
    return f"{AUTH_URL}?{urlencode(query)}"


def code_from_redirect(text):
    """Accept the full redirect URL or the bare code."""
    text = text.strip()
    codes = parse_qs(urlparse(text).query).get("code")
    if codes:
        return codes[0]
    if "://" in text:
        raise RuntimeError("That address has no code= in it. Paste the page you land on after agreeing on eBay.")
    return unquote(text)


def _token(client_id, client_secret, data, field):
    response = requests.post(TOKEN_URL, auth=(client_id, client_secret), data=data, timeout=30)
    try:
        body = response.json()
    except ValueError:
        raise RuntimeError(f"eBay: HTTP {response.status_code}")
    if not isinstance(body, dict):
        raise RuntimeError(f"eBay: HTTP {response.status_code}")
    if not response.ok:
        raise RuntimeError(f"eBay: {body.get('error_description', response.status_code)}")
    if not body.get(field):
        raise RuntimeError("eBay: unexpected reply")
    return body[field]


def exchange_code(client_id, client_secret, runame, code):
    """Swap the consent code for a refresh token (valid about 18 months)."""
    data = {"grant_type": "authorization_code", "code": code, "redirect_uri": runame}
    return _token(client_id, client_secret, data, "refresh_token")


def access_token(client_id, client_secret, refresh_token):
    data = {"grant_type": "refresh_token", "refresh_token": refresh_token}
    return _token(client_id, client_secret, data, "access_token")


def _trading(token, call, inner_xml):
    # listings made on the site and buyer Best Offers only exist in the older XML API
    body = (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<{call}Request xmlns="{NS["e"]}">{inner_xml}</{call}Request>'
    )
    headers = {
        "X-EBAY-API-SITEID": "0",
        "X-EBAY-API-COMPATIBILITY-LEVEL": "1451",
        "X-EBAY-API-CALL-NAME": call,
        "X-EBAY-API-IAF-TOKEN": token,
        "Content-Type": "text/xml",
    }
    response = requests.post(TRADING_URL, headers=headers, data=body.encode(), timeout=30)
    try:
        root = ET.fromstring(response.content)
    except ET.ParseError:  # outages come back as an HTML page
        raise RuntimeError(f"eBay: HTTP {response.status_code}")
    if root.findtext("e:Ack", namespaces=NS) not in ("Success", "Warning"):
        message = root.findtext("e:Errors/e:LongMessage", namespaces=NS)
        raise RuntimeError(f"eBay: {message or response.status_code}")
    return root


def _money(node, path):
    price = node.find(path, NS)
    if price is None or not price.text:
        return ""
    return f"{price.text} {price.get('currencyID', '')}".strip()


def active_listings(token):
    items, page, pages = [], 1, 1
    while page <= pages:
        root = _trading(
            token,
            "GetMyeBaySelling",
            "<ActiveList><Pagination><EntriesPerPage>200</EntriesPerPage>"
            f"<PageNumber>{page}</PageNumber></Pagination></ActiveList>",
        )
        for item in root.iterfind("e:ActiveList/e:ItemArray/e:Item", NS):
            items.append({
                "item_id": item.findtext("e:ItemID", namespaces=NS),
                "title": item.findtext("e:Title", namespaces=NS),
                "price": _money(item, "e:SellingStatus/e:CurrentPrice"),
                "watchers": item.findtext("e:WatchCount", "0", NS),
                "url": item.findtext("e:ListingDetails/e:ViewItemURL", namespaces=NS),
            })
        pages = int(root.findtext("e:ActiveList/e:PaginationResult/e:TotalNumberOfPages", "1", NS))
        page += 1
    return items


def best_offers(token):
    """Active Best Offers on all of the account's items."""
    offers, page, pages = [], 1, 1
    while page <= pages:
        root = _trading(
            token,
            "GetBestOffers",
            f"<DetailLevel>ReturnAll</DetailLevel><Pagination><PageNumber>{page}</PageNumber></Pagination>",
        )
        for group in root.iterfind("e:ItemBestOffersArray/e:ItemBestOffers", NS):
            for offer in group.iterfind("e:BestOfferArray/e:BestOffer", NS):
                offers.append({
                    "item_id": group.findtext("e:Item/e:ItemID", namespaces=NS),
                    "title": group.findtext("e:Item/e:Title", namespaces=NS),
                    "offer": _money(offer, "e:Price"),
                    "buyer": offer.findtext("e:Buyer/e:UserID", namespaces=NS),
                    "message": offer.findtext("e:BuyerMessage", namespaces=NS),
                    "expires": offer.findtext("e:ExpirationTime", namespaces=NS),
                })
        pages = int(root.findtext("e:PaginationResult/e:TotalNumberOfPages", "1", NS))
        page += 1
    return offers


def orders(token):
    rows = []
    since = datetime.now(timezone.utc) - timedelta(days=ORDER_DAYS)
    while True:
        response = requests.get(
            ORDERS_URL,
            headers={"Authorization": f"Bearer {token}"},
            params={
                "limit": 50,
                "offset": len(rows),
                "filter": f"creationdate:[{since:%Y-%m-%dT%H:%M:%S}.000Z..]",
            },
            timeout=30,
        )
        try:
            body = response.json()
        except ValueError:
            raise RuntimeError(f"eBay: HTTP {response.status_code}")
        if not isinstance(body, dict):
            raise RuntimeError(f"eBay: HTTP {response.status_code}")
        if not response.ok:
            error = (body.get("errors") or [{}])[0]
            raise RuntimeError(f"eBay: {error.get('longMessage') or error.get('message') or response.status_code}")
        for order in body.get("orders") or []:
            total = (order.get("pricingSummary") or {}).get("total") or {}
            fee = order.get("totalMarketplaceFee") or {}
            rows.append({
                "order_id": order.get("orderId"),
                "date": order.get("creationDate"),
                "items": ", ".join(line.get("title", "") for line in order.get("lineItems") or []),
                "buyer": (order.get("buyer") or {}).get("username"),
                "total": f"{total.get('value', '')} {total.get('currency', '')}".strip(),
                "ebay_fee": f"{fee.get('value', '')} {fee.get('currency', '')}".strip(),
                "payment": order.get("orderPaymentStatus"),
                "fulfillment": order.get("orderFulfillmentStatus"),
            })
        if len(rows) >= MAX_ORDERS:
            return rows[:MAX_ORDERS]
        if not (body.get("next") and body.get("orders")):
            return rows
