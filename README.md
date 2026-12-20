# FEM Simplifier

Semplifica geometrie CAD per l'analisi agli elementi finiti: ripara il modello, rimuove fori e raccordi sotto soglia, unisce le facce complanari, collega i corpi di un assieme e confronta la mesh prima e dopo. Basato su Open CASCADE (OCCT) e Gmsh.

```bash
pip install -e .[dev]
python examples/make_sample.py examples/bracket.step
femsimp examples/bracket.step -o out/bracket_s.step --hole 8 --fillet 3 --mesh 5 --report out/report.json
femsimp assieme.step -o assieme_s.brep --hole 10 --imprint --mesh 5 --mesh-out assieme_s.inp   # assiemi
pytest
```

## Struttura

| Percorso | Contenuto |
| --- | --- |
| `femsimp/` | pacchetto Python (un modulo per passo della pipeline) |
| `examples/make_sample.py` | genera il pezzo di prova `bracket.step` |
| `tests/test_pipeline.py` | test automatici |
| `CLAUDE.md` | regole di lavoro sul progetto |

## Documentazione

- [Guida per lo sviluppatore](https://claude.ai/artifact/6RAMe4ikskAqCdRn9JiTLT): architettura, algoritmi, API, test, come estendere
- [Manuale utente](https://claude.ai/artifact/Luzu8FjBDRTwsshBmciy4X): installazione, uso, opzioni, soglie, report, problemi

I due documenti vanno aggiornati a ogni modifica del codice (vedi `CLAUDE.md`).
