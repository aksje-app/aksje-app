# Datakontroll for Shadow-målinger

Learning-jobben kjører en kontroll ved første oppstart og deretter mandag, onsdag og fredag i norsk tid. Siste resultat og opptil tolv kontroller ligger i `controlled_learning/measurement_audit.json`. Learning 2.0 viser siste kontroll med tidspunkt og commit. Render-loggen inneholder samme resultat fra arbeideren.

Kontrollen går gjennom hele det lagrede observasjonssettet. Den teller karantene og eldre målemetoder separat. For gjeldende metode kontrolleres første børsåpning etter signalet, riktig sluttdato for 1, 5, 20 og 60 handelsdager og at lukkekursen var tilgjengelig ved måling. Kursavkastning, indeksavkastning og meravkastning beregnes på nytt fra lagrede kildepriser. Den viser antall forfalte, lagrede, kontrollerte og manglende målinger per horisont. Manglende indeks eller manglende instrumentmerking i eldre kildepriser gjør kontrollen ufullstendig. Tallene dokumenterer samsvar med lagrede priser og børsøkter. En separat kontroll mot en uavhengig prisleverandør og dokumentert nettoeffekt i NOK krever andre kilder.

En kontrollaksje knyttes til én registrert kjøpskandidat fra samme signalrapport, marked og sektor. Deretter velges den nærmeste på score blant de tilgjengelige kontrollene. Begge utfall må ha samme horisontdato for å inngå i sammenligningen. Tidligere observasjoner uten en lagret kobling er fortsatt med i beskrivende horisontstatistikk. De inngår ikke i beregningen av utvalgets merverdi.

## Reproduserbar kontroll

Release-gaten kjører `tests/test_learning_signal_coverage_basis.py` med isolert PostgreSQL. Testen registrerer et felles signalgrunnlag med en riktig og en feil sektor som mulige kontroller, måler faktiske børsøkter med kjente, syntetiske kurser, leser de lagrede resultatene og regner dem etter. Den forventer +8 og −7 prosentpoeng etter fem handelsdager, påviser endret datostempel og kursgrunnlag, og kontrollerer at repetisjon samme dag ikke oppretter en ny kvittering. En egen test sender inn en serie med feil indeksidentitet og kontrollerer at den ikke gir meravkastning.

`AVVIK` viser målte uoverensstemmelser. `UFULLSTENDIG` viser hull i dekningen. `INGEN_MÅLINGER` viser at kontrollen manglet modne utfall. `KONTROLL_FEILET` krever lesing av Render-loggen. Datakontrollen endrer ingen observasjoner.

Den daglige Shadow-meldingen viser driftsstatus, siste datakontroll og siste døgns nye observasjoner og målinger. En datakontroll eldre enn fire dager merkes som utdatert. Bruttoavkastning på tvers av Shadow-gruppene og historiske arkivtall brukes i den detaljerte visningen. Pushover viser hvor mange dokumenterte kontrollpar som finnes etter 20 børsdager.

## Uavhengig kontroll av amerikanske kurser

Den ordinære Learning-jobben leser faktiske produksjonsobservasjoner ved første kjøring og deretter mandag, onsdag og fredag. Nasdaq leverer åpnings- og sluttkurser og utbyttehistorikk. Kontrollens børskalender kommer fra `exchange_calendars`, og den beregner avkastningen med `Decimal` uten å kalle appens kursberegner. Den krever kurser på samtlige børsdager i vinduet, verifiserer instrumentidentitet og sjekker at åpningskursen avviker høyst 0,01 USD og bruttoavkastningen høyst 0,10 prosentpoeng. Både kildetall og avvik lagres i kvitteringen. Differansen mellom de to aksjene beregnes direkte i USD. Måletesten verifiserer ikke at appens indeksserie eller valutakurser er korrekte.

Kandidaten i et prospektivt par må finnes i den uforanderlige signalkvitteringen. Begge observasjonene må ha samsvarende frosne opplysninger fra samme rapport og være registrert før den målte åpningen. Kontrollaksjen må være eksplisitt koblet til kandidaten. Før 20 børsdager kan en kortere horisont verifisere kjeden. Et historisk par kan verifisere kursgrunnlaget for gamle produksjonsobservasjoner. Det merkes som etterhåndskontroll og inngår ikke i prospektiv evidens. Ved fravær av egnede par kan én produksjonsobservasjon kontrolleres som teknisk delbevis.

Kvitteringen viser antall registrerte par, amerikanske par med 20 børsdager og status for forsøket, under **Learning 2.0 → Datakontroll for Shadow-målinger**. Verifikatoren lagrer maksimalt tolv kvitteringer, gjør høyst tre forsøk per kjøring og endrer ingen forskningsresultater eller posisjoner. Nasdaq-kilden dekker amerikanske aksjer. Netto i NOK krever uavhengig dokumenterte valutakurser ved begge tidspunkter og dokumenterte kostnader. Et godkjent bruttopar alene gir ingen statistisk konklusjon om aksjeutvalget.
