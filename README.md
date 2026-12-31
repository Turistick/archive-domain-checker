# Archive Domain Checker

**What did a website used to say?** Sample archived pages, inspect the surrounding text of each match, and follow the evidence back to a capture. A term in a URL is reported separately from a term found in page content.

Python 3.10+ · MIT · Wayback Machine · Optional Common Crawl

## Try it offline

From a checkout or extracted source archive, in a virtual environment, run

```sh
python -m pip install .
archive-check --html examples/sample.html --keyword library
```

The synthetic page returns two findings for *library*, one in the title and one in the body. Each includes an excerpt. Offline mode reads UTF-8 HTML locally and makes no network requests.

## Research a public domain

```sh
archive-check --domain example.org --start 2018 --end 2022 --pages 4 --keyword education
```

Repeat `--domain` for a batch or `--keyword` for more literal terms. Add `--common-crawl` to sample up to two additional indexes. Online mode returns a JSON array. Each result contains:

| Field | What to inspect |
| --- | --- |
| `pages` | Capture time, source, evidence link, estimated language, excerpts and page text |
| `url_findings` | Matches in indexed URLs, even when page text is unavailable |
| `redirects` | Redirect evidence recorded in headers or HTML |
| `errors` | Collection failures that can leave gaps in coverage |

The sampler favors some matching URLs and distributes the remaining slots across time. The page limit (1–50, default 6) limits attempted captures, not index requests. Built-in multilingual patterns can match educational content. Review excerpts before drawing conclusions. A missing capture or an empty sample cannot establish a domain's history.

The CLI writes UTF-8 JSON to stdout. Exit 1 means collection errors occurred and the JSON may still be useful. Exit 2 indicates invalid input. Some diagnostic messages retain the original Russian wording.

## Python API

```python
from archive_domain_checker import analyze_html, check_domain

page = analyze_html("<title>Community library</title>", keywords=["library"])
print(page["findings"][0]["location"])  # Title

report = check_domain("example.org", start=2019, end=2021, pages=3)
for capture in report["pages"]:
    print(capture["timestamp"], capture["language"], capture["evidence"])
```

## Privacy and responsible use

Online queries disclose the requested domain to the selected archive services. Only use public domains appropriate for disclosure. HTTP redirects are skipped, which can reduce coverage. Respect archive usage limits. Reports can contain sensitive archived text and URLs. Keep them private and use synthetic reproductions in issues.

## Development

Run `python -m unittest discover -s tests -v` after installation. Tests use synthetic inputs and mocked archive responses. See [Contributing](CONTRIBUTING.md).

Version 1.5.0 is the first standalone distribution of the analysis engine from a desktop tool. The desktop UI, local history and AI integrations are outside this package.
