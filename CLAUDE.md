# Regole del progetto FEM Simplifier

Preprocessore di geometria per FEM basato su Open CASCADE (binding `cadquery-ocp` 7.x); Gmsh è facoltativo e serve solo alla mesh da riga di comando. Lingua del progetto: italiano (commenti, messaggi, documentazione).

## Regole obbligatorie

1. **Ogni file va commentato.** Ogni modulo ha una docstring che spiega a cosa serve; ogni funzione e classe ha una docstring con parametri, valore restituito e comportamento nei casi limite; i passaggi non ovvi hanno un commento che spiega il perché, non solo il cosa. Vale anche per test, esempi e file di configurazione.
2. **Documentazione sempre aggiornata.** A ogni modifica del codice si aggiornano, nella stessa sessione di lavoro:
   - la [Guida per lo sviluppatore](https://claude.ai/artifact/6RAMe4ikskAqCdRn9JiTLT): architettura (tabella dei file), algoritmi, API interna, test, estendere, roadmap e limiti;
   - il [Manuale utente](https://claude.ai/artifact/Luzu8FjBDRTwsshBmciy4X): opzioni della riga di comando, avvio rapido, soglie, campi del report, risoluzione dei problemi.
   Se una modifica non tocca un documento, va detto esplicitamente nel riepilogo.
3. **Test.** Ogni nuova funzione ha almeno un test in `tests/`, con un controllo sul volume atteso quando cambia la geometria. `pytest` deve passare prima di ogni commit.
4. **Versione.** `femsimp/__init__.py`, `pyproject.toml` e i documenti riportano la stessa versione.

## Note tecniche

- In OCP i metodi statici hanno il suffisso `_s` (`TopoDS.Face_s`, `BRepTools.UVBounds_s`).
- Non passare a `cadquery-ocp` 8: cambia l'API (vedi `pyproject.toml`).
- Lo STEP non conserva le facce condivise dell'imprint: usare `.brep` o generare subito la mesh.
- Gli indici delle facce sono 1-based, come nelle mappe OCCT.
- Gmsh (GPL) sta solo negli extra `mesh` e `dev`: si importa dentro `mesh.load_gmsh`, mai in testa a un modulo.
- `femsimp/gui` non importa mai `mesh` né `pipeline`: l'interfaccia deve funzionare senza Gmsh.
- Nell'interfaccia ogni modifica al documento passa da `MainWindow.modify`, che gestisce annulla, errori e aggiornamento dei pannelli.
- Le shape sono immutabili: un'operazione assegna una shape nuova a `Body.shape`, non modifica quella esistente.
