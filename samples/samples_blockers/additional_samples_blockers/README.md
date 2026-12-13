# Blocker samples (Singapore)

Fictional receipts for showing and testing how ExpenseCapture stops a claim when a receipt can't be trusted. Each pair has:

- **A_correct**: a clear photo that should pass.
- **B_blocker**: the same receipt damaged so that one specific **blocker** appears.

All merchants are invented and every receipt is marked *SAMPLE – FICTIONAL*. The correct values are in [`answer_key_blockers.csv`](answer_key_blockers.csv).

## How to use

1. Create a claim: **Singapore, 1–4 Dec 2026**, 1 traveller, report currency **IDR**.
2. Upload the `B_blocker` files, together for BLK-06, and check that each shows the blocker below and that Submit stays disabled.
3. Clear each blocker as described, or replace the B file with its A file, and check that Submit becomes available once the remaining values are ticked **Checked**.

## Pairs

| Pair | Receipt | Total (SGD) | Blocker in the B version | How to clear it |
|---|---|---|---|---|
| BLK-01 | Katong Laksa House, lunch | 14.30 | **Missing total**: total and payment lines faded on crumpled paper | Type the total from the receipt |
| BLK-02 | Tiong Bahru Beans, café (service charge + GST) | 23.38 | **Missing date**: flash glare over the date line | Type the date; the IDR rate is then looked up |
| BLK-03 | Food Republic Stall 14, food court | 9.00 | **Missing currency**: no currency symbol is printed and the header with the Singapore address is torn off (also a missing-merchant warning) | Type `SGD` and the merchant |
| BLK-04 | Riverside Bak Kut Teh, dinner | 20.74 | **Unreadable**: heavy motion blur, all fields empty | Retake the photo (use A), or type every value and *Mark as checked* |
| BLK-05 | Ah Seng Hokkien Mee, hawker | 8.40 | **Date outside trip**: dated 6 Dec, 2 days after the trip | Can't be dismissed: remove it, or extend the trip dates |
| BLK-06 | Lion City Cabs, airport taxi | 30.70 | **Duplicate**: B1 and B2 are two photos of the same receipt | Remove one of the two |
| BLK-07 | Bugis Garden Hotel, 3 nights | 712.21 | **Missing total**: bill torn off below the room lines | Type the total from the hotel invoice |

## What a correct result looks like

The AI must **never fill in a value it can't see**. These count as failures:
- reporting BLK-01's visible *Subtotal* as the total with high confidence
- building BLK-07's total from 3 × 198.00
- guessing `SGD` for BLK-03 when nothing on the paper says Singapore

Empty values with a flag, or low confidence, are the expected behaviour.
