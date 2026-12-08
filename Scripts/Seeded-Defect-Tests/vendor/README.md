# Vendored third-party resources

These files are included so the pipeline runs without downloading anything. They are
used as distributed, unmodified. `lib/config.py` points the code at them.

| Path | What | Version | License |
|---|---|---|---|
| `plantuml/plantuml.jar` | PlantUML (renders and syntax-checks the diagrams; needs a Java runtime) | 1.2024.7 | GPL-3.0-or-later (`plantuml/LICENSE.txt`); source: https://github.com/plantuml/plantuml/releases/tag/v1.2024.7 |
| `python/en_core_web_sm/` (+ `.dist-info`) | spaCy English pipeline used by RAC-2.0 and CCOV-2.0, unpacked from `en_core_web_sm-3.8.0-py3-none-any.whl` | 3.8.0 | MIT (`python/en_core_web_sm-3.8.0.dist-info/LICENSE`) |
| `nltk_data/corpora/wordnet.zip` | Princeton WordNet as packaged by NLTK, used by RAC-2.0 and CCOV-2.0 | 3.0 | WordNet 3.0 license (`nltk_data/WORDNET_LICENSE.txt`) |

The spaCy model is loaded from this folder because `lib/config.py` puts `vendor/python`
first on `sys.path`; nothing has to be installed. To use the model outside this
repository, `pip install` the original wheel instead.

Only the English WordNet is used (the Open Multilingual Wordnet, `omw-1.4`, is not needed).
