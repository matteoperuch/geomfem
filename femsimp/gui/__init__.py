"""Interfaccia grafica di FEM Simplifier: un CAD diretto con layout in stile SpaceClaim.

Il sottopacchetto è separato dalla pipeline a riga di comando e non importa mai
`femsimp.mesh` né `femsimp.pipeline`: la meshatura (e quindi Gmsh) non serve
per usare l'interfaccia.

    app          avvio dell'applicazione (comando `femsimp-gui`)
    main_window  finestra principale: ribbon, pannelli, menu, comandi
    viewer       vista 3D Open CASCADE dentro un widget Qt
    tools        strumenti interattivi (Seleziona, Tira, Sposta, Riempi, ...)
    sketch_tools strumenti di schizzo: piano, curve, quote, modifica
    panels       Struttura, Selezione, Gruppi, Viste, Opzioni, Proprietà
    ribbon       barra multifunzione a schede
    icons        icone disegnate in SVG
    theme        colori e foglio di stile
    document     modello dati: albero dei componenti, corpi, gruppi, annulla
    files        apertura e salvataggio (STEP con nomi e colori, BREP, .femcad)
    sketch       schizzo 2D: curve su un piano e regioni chiuse che ne risultano
    sketch_ops   taglio, raccordo e offset delle curve di uno schizzo
    ops          operazioni di modellazione sui solidi
    query        misure e descrizione di facce, spigoli e vertici
    power        Power Selection: ricerca di geometria simile

I moduli document, files, sketch, sketch_ops, ops, query e power non dipendono da Qt: si possono
usare e testare senza aprire finestre.
"""
