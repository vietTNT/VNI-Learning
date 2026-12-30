# JMdict source and attribution

VNI-LEARNING uses JMdict data maintained by the Electronic Dictionary Research
and Development Group (EDRDG) to verify Japanese written-form/reading
relationships and precompute Kanji → Hiragana distractors.

- Project: https://www.edrdg.org/wiki/index.php/JMdict-EDICT_Dictionary_Project
- Licence: Creative Commons Attribution-ShareAlike 4.0
- Licence statement: https://www.edrdg.org/edrdg/licence.html
- Download used by the importer: http://ftp.edrdg.org/pub/Nihongo/JMdict_e.gz

The imported snapshot version, generation date, SHA-256 checksum, download time,
and import time are stored in `LexiconSnapshot` and shown by the application's
About / Sources screen. Large snapshot files under `Backend/data/lexicon/` are
intentionally excluded from Git.

EDRDG requires applications using JMdict to acknowledge the source and to keep
dictionary versions updated. Production operations should import a current
snapshot regularly (at least monthly), revalidate stored distractors, then run
the QA report before making the new snapshot active.
