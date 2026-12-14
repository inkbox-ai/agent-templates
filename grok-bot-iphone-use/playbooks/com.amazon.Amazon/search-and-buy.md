# Amazon: search, read results, buy

- **Search:** `phone_open_url("https://www.amazon.com/s?k=<words+joined+by+plus>")` opens the results in the Amazon app. Read the returned screenshot. That's one call.
- **Sponsored cards come first.** Labels start with `Sponsored`. Report the first result that isn't sponsored, and say so if the top card was an ad.
- **Open a product:** `phone_tap_text("<distinctive words from the title>")`. Product page link: `https://www.amazon.com/dp/<ASIN>`.
- **More results:** `phone_scroll("down", 1)` shows roughly two or three more.
- **Buy:** on the product page tap `Buy Now` (scroll one screen if it isn't visible). The checkout page shows `Ship to`, `Pay with` and `Total`. Read them to the user, then call `phone_request_approval("Buy <item> for <total>?")`. Only if approved, tap `Place your order`. Success shows `Order placed`.
- `Add to cart` is the cart route. `Your Amazon` in the bottom bar has orders and lists.
- Never tap `Place your order` without an approval for that exact item and total.
