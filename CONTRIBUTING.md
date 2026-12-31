# Contributing

Use Python 3.10 or later. Create a virtual environment, run `python -m pip install -e .` and then `python -m unittest discover -s tests -v` from the repository root.

For a parser bug, provide a minimal invented HTML snippet, the expected finding and actual result. Use example.org or .invalid addresses. Never include real reports, tokens, customer lists or local configuration. Mock all network access in new tests.

Keep pull requests focused. Include a regression test and document changes to output fields. Useful first contributions include translating remaining diagnostics and adding language detection fixtures for short or mixed-language pages.
