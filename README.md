# FEM Simplifier

Semplifica geometrie CAD per l'analisi agli elementi finiti: ripara il modello, rimuove fori e raccordi sotto soglia, unisce le facce complanari, collega i corpi di un assieme e confronta la mesh prima e dopo. Basato su Open CASCADE (OCCT); la mesh di confronto usa Gmsh, facoltativo.

```bash
pip install -e .[dev]
python examples/make_sample.py examples/bracket.step
femsimp examples/bracket.step -o out/bracket_s.step --hole 8 --fillet 3 --mesh 5 --report out/report.json
femsimp assieme.step -o assieme_s.brep --hole 10 --imprint --mesh 5 --mesh-out assieme_s.inp   # assiemi
pytest
```

Gmsh serve solo per `--mesh` e `--mesh-out` e non viene installato con il pacchetto base né con l'interfaccia grafica. Per aggiungerlo: `python -m pip install -e ".[mesh]"` (`[dev]` lo comprende già, per i test).

## Interfaccia grafica

CAD con layout in stile SpaceClaim, senza meshatura. Su Windows: doppio clic su `avvia_cad.bat`. Da terminale:

```bash
python -m pip install -e ".[gui]"
python -m femsimp.gui examples/assieme.step
```

| Zona | Cosa funziona |
| --- | --- |
| Struttura | albero di componenti e corpi: visibilità, F2 rinomina, trascinamento, componente attivo |
| Selezione | Power Selection: fori e raccordi uguali, stesso raggio, area, facce coassiali, complanari, parallele, catene tangenti, ricerche con soglia |
| Gruppi e Viste | selezioni con nome che seguono le modifiche alla geometria e si importano in FemSuite per vincoli, carichi e contatti; viste standard, viste salvate, precedente e successiva |
| Opzioni | parametri dello strumento attivo, ripetuti come icone accanto alla vista |
| Proprietà | nome, colore, opacità, materiale, volume, massa, ingombro, dati di facce e spigoli |
| Schizzo | piano globale o faccia piana; linee, rettangoli, cerchi, archi e spline con quote e agganci; Offset, Taglia e Raccorda; Tira trasforma un profilo chiuso in un solido, un'aggiunta o un taglio |
| Strumenti | Tira, Sposta, Riempi, Dividi (corpi, facce e lati), Combina, Svuota, Specchio, Serie lineare, Sezione, Misura, Semplifica, Facce piccole, Scomponi (profili e travi saldate), Superficie media (top, middle, bottom), Estrai travi (asse, profilo e nodi), primitive |
| File | apre STEP, BREP e `.femcad`; il formato `.femcad` conserva anche gruppi e viste |

I pulsanti col bordo tratteggiato sono segnaposto: Proietta, Interferenze, Facce mancanti, Cuci, Spigoli piccoli, Imprint, Volume fluido.

Mouse: clic seleziona (Ctrl aggiunge), doppio clic estende, tasto centrale ruota (Ctrl trasla, Maiusc zoom), rotella zoom. Invio applica, Esc annulla.

I test della finestra richiedono uno schermo; su Linux senza schermo: `xvfb-run -s "-screen 0 1440x900x24" pytest`.

## Struttura

| Percorso | Contenuto |
| --- | --- |
| `femsimp/` | pacchetto Python (un modulo per passo della pipeline) |
| `femsimp/gui/` | interfaccia grafica (Qt e viewer Open CASCADE) |
| `avvia_cad.bat` | avvio dell'interfaccia su Windows |
| `examples/make_assembly.py` | genera l'assieme di prova `assieme.step` |
| `examples/make_thin.py` | genera la lamiera nervata `lamiera.step`, per Superficie media |
| `examples/make_frame.py` | genera il telaio `telaio.step`, per Estrai travi |
| `examples/make_beam.py` | genera la trave saldata `trave.step`, per Scomponi |
| `examples/make_sample.py` | genera il pezzo di prova `bracket.step` |
| `tests/test_pipeline.py` | test della pipeline |
| `tests/test_midsurface.py` | test delle superfici medie, con le aree attese |
| `tests/test_sketch.py` | test dello schizzo: regioni, quote, offset, taglio, raccordo, estrusione e salvataggio |
| `tests/test_split.py` | test di Dividi su corpi, facce e lati |
| `tests/test_groups.py` | test dei gruppi: seguono la geometria e si salvano per FemSuite |
| `tests/test_beams.py` | test dell'estrazione delle travi, contro formule e tabelle |
| `tests/test_thinwalls.py` | test della scomposizione, con i volumi attesi |
| `tests/test_gui_core.py` | test del modello dati e delle operazioni dell'interfaccia |
| `tests/test_gui_window.py` | test della finestra con mouse simulato |
| `CLAUDE.md` | regole di lavoro sul progetto |

## Documentazione

- [Guida per lo sviluppatore](https://claude.ai/artifact/6RAMe4ikskAqCdRn9JiTLT): architettura, algoritmi, API, test, come estendere
- [Manuale utente](https://claude.ai/artifact/Luzu8FjBDRTwsshBmciy4X): installazione, uso, opzioni, soglie, report, problemi

I due documenti vanno aggiornati a ogni modifica del codice (vedi `CLAUDE.md`).
