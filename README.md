# FEM Simplifier

Semplifica geometrie CAD per l'analisi agli elementi finiti: ripara il modello, rimuove fori e raccordi sotto soglia, unisce le facce complanari e confronta la mesh prima e dopo.

```bash
pip install -e .[dev]
python examples/make_sample.py examples/bracket.step
femsimp examples/bracket.step -o out/bracket_s.step --hole 8 --fillet 3 --mesh 5 --report out/report.json
femsimp assieme.step -o assieme_s.brep --hole 10 --imprint --mesh 5 --mesh-out assieme_s.inp   # assiemi
pytest
```

Documentazione completa: guida per lo sviluppatore e manuale utente (documenti separati).
