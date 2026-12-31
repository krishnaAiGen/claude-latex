# Writing-mode tests

Does the editor do what people in different fields ask, without damaging their paper?

| Part | What it checks | Cost |
|---|---|---|
| `papers/` | 14 small, realistic papers: CS, maths, physics, chemistry, biology, medicine, economics, linguistics, history, engineering, logic, Chinese and Russian, a thesis in several files, slides | |
| `test_papers.py` | No false alarms on a healthy paper, every section can be opened, typical edits land exactly and the paper still builds | free |
| `test_hostile_text.py` | Other alphabets, emoji, Windows line endings, old encodings, very long files, odd file names | free |
| `test_misquotes.py` | The AI quotes the text wrongly: it is understood or refused, never applied to something else | free |
| `test_working_together.py` | The user types, deletes or says no while the AI is editing | free |
| `test_faults.py` | 28 common LaTeX mistakes: the report names the right file, line and cause | free |
| `test_data_tables.py` | Tables from real spreadsheets | free |
| `live.py` | 26 requests in users' own words, run by the whole agent with a real model | about $0.01 each |

Run from `backend/`:

```bash
.venv/bin/python -m pytest tests/writing            # needs TeX; about 5 minutes
.venv/bin/python -m pytest tests/writing -k biology # one field
.venv/bin/python -m tests.writing.live --budget 0.5 # real model, stops at 50 cents
```

How chat displays TeX is tested in `frontend/src/components/__tests__/ChatMessage.test.tsx`.

## Adding a case

When a user reports a problem, first make it fail here.

- **An edit went wrong:** add `(old, new)` to that field in `edits.py`.
- **An error was missed or misreported:** add a line to `FAULTS` in `test_faults.py`.
- **A correct paper was "fixed":** add it to `FINE` in `test_faults.py`.
- **The AI did the wrong thing:** add an `Ask` to `ASKS` in `live.py`, with a check that code can decide.

Only S3, the database and the models are replaced (`harness.py`). Keep it that way: the bug
that scrambled papers was missed because the older tests also replaced the step that writes
to the live document.
