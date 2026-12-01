# Study guides

Start with **`SHARED_GUIDE.md`** (the whole system end to end), then your own guide:

| Member | Guide | Area |
|---|---|---|
| Omar Akram (2023/01749) | `01_OMAR.md` | architecture, API, configuration, deployment, integration tests |
| Reem Abobakr (2023/01478) | `02_REEM.md` | broker, scheduling, atomic claims, leader election |
| Malak Mohamed (2023/02654) | `03_MALAK.md` | workers, handlers, failure detection, recovery, retries |
| Lama Hassan Ataturk (2023/00580) | `04_LAMA.md` | schema, migrations, lifecycle state machine, idempotency |
| Habiba Ahmed Mahmoud (2023/06098) | `05_HABIBA.md` | dashboard, agent, autoscaler, evaluation |

Each guide has the same ten sections: source files, responsibilities, key decisions, algorithms, communication,
theory, failure scenarios, demo responsibilities, code walkthrough, and expected questions with answers.
System-level viva questions are in `../VIVA_QA.md`.

How to study: read your guide with the code open side by side, run your component's tests
(`docs/study-guides/0X_*.md` §1 lists them), then explain the *Shared guide* §2 aloud to a teammate. The
responsibility split organises development, verification and presentation; every member should still be able to
explain the whole system.
