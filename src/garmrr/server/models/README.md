# models

Data and rules of the server that work without the outside world: no network, files, database or settings. What the agent needs too is in [its own models](../../agent/models/README.md).

| | |
| --- | --- |
| `job.py` | One piece of work from the queue |
| `commands.py` | What people can tell garmrr in a comment |
| `config.py` | The rules for `.garmrr.json` |
| `verdict.py` | Whether a pull request looks safe to merge |
| `presentation.py` | All wording and emoji that people see |
