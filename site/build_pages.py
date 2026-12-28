"""Overlay launch pages on a populated FlashProve-Serve gh-pages or offline tree."""
import argparse
from pathlib import Path
import re
import shutil

ROOT = Path(__file__).resolve().parent
BASE = "https://s-jol.github.io/FlashProve-Serve/"
RELEASE = "https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0.4/"
CARDS = {"index": "model_swap.png", "research": "service.png", "outage": "outage.png"}


def metadata(text, name):
    title = re.search(r"<title>(.*?)</title>", text)[1]
    description = re.search(r'<meta name="description" content="(.*?)">', text)[1]
    url = BASE + (name + ".html" if name != "index" else "")
    tags = [f'<link rel="canonical" href="{url}">', f'<meta property="og:url" content="{url}">',
            '<meta property="og:type" content="website">', '<meta name="twitter:card" content="summary_large_image">']
    for key, value in [("title", title), ("description", description), ("image", BASE + CARDS[name])]:
        tags.extend([f'<meta property="og:{key}" content="{value}">',
                     f'<meta name="twitter:{key}" content="{value}">'])
    return text.replace("</head>", "\n".join(tags) + "\n</head>")


def build(target):
    original = (target / "index.html").read_text()
    header = re.search(r'<header class="fp-head">.*?</header>', original)[0]
    footer = re.search(r'<footer class="fp-foot">.*?</footer>', original)[0]
    replay = "replay.zip" if (target / "replay.zip").exists() else RELEASE + "FlashProve-Serve-replay.zip"
    for name in CARDS:
        text = metadata((ROOT / (name + ".html")).read_text(), name)
        text = text.replace("<!-- navigation -->", header).replace("<!-- colophon -->", footer)
        (target / (name + ".html")).write_text(text.replace('href="replay.zip"', f'href="{replay}"'))
    for item in target.glob("*.html"):
        text = old = item.read_text()
        if 'class="fp-head"' not in text:
            continue
        if 'href="research.html"' not in text.split("</header>", 1)[0]:
            text = text.replace('<a href="paper.pdf">Paper</a>', '<a href="paper.pdf">Paper</a><a href="research.html">Author</a>', 1)
        text = text.replace('<a href="mailto:sl12160010@gmail.com">Liang Song ↗</a>',
                            '<a href="research.html">Liang Song</a><a href="mailto:sl12160010@gmail.com">Email ↗</a>')
        if item.name == "compare.html":
            text = text.replace("Support reran it. How do I check my reply?", "Did the service change? Check the signed replies.")
            text = text.replace('href="#bug">Replay the bug', 'href="outage.html">Replay the bug')
            text = text.replace('I tried two ways to downgrade my own API. How often did the reply exceed the original model’s audit limit?',
                                'Your API still names the same model. What can you check? In this controlled experiment, the provider changed the route or weight precision.')
        if text != old:
            item.write_text(text)
    for name in ["incident", "outage-log", "outage", "share", "home-audit"]:
        shutil.copyfile(ROOT.parent / "demo" / "js" / (name + ".mjs"), target / "js" / (name + ".mjs"))
    for name in ["site.css", "outage.png", "model_swap.png"]:
        shutil.copyfile(ROOT / name, target / name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    build(parser.parse_args().target)
