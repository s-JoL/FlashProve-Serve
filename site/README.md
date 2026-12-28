# FlashProve-Serve website

The [project site](https://s-jol.github.io/FlashProve-Serve/) lets you check two saved API replies against an 8B model. Both programs passed the same tests. Click **Check both replies** to verify their scores locally. [Follow the protocol](https://s-jol.github.io/FlashProve-Serve/engineering.html), [compare signed replies](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06) or [inspect private reasoning counts](https://s-jol.github.io/FlashProve-Serve/hidden.html).

[service.svg](service.svg) illustrates the customer protocol and the settings that depend on the model.

The [outage replay](https://s-jol.github.io/FlashProve-Serve/outage.html) pairs a code example with two verifiable deliveries. [Liang Song’s research page](https://s-jol.github.io/FlashProve-Serve/research.html) links each result to its evidence.

To rebuild the homepage, outage replay, author page and navigation in a populated Pages checkout, run `python3 site/build_pages.py /path/to/gh-pages` from the main checkout. This reuses the existing navigation, footer and proof assets. Serve the resulting directory over HTTP. The outage social card is a 1200 × 630 browser render of `outage-card.html`.

This directory contains the homepage template and shared styles. The published site combines them with the demos, articles and replay data. The [deployed files](https://github.com/s-JoL/FlashProve-Serve/tree/gh-pages) include the large proof objects. The [replay archive](https://github.com/s-JoL/FlashProve-Serve/releases/latest) is the simplest way to verify all 30 records offline.
