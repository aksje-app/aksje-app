# Learning 2.0

Versjon v19.22.0-rc16.34s. Basis er PR #229 og `main` på `67978090`. Render viste webdeploy `dep-dcdjjqu7bikc73ehs3c0` som aktiv fra 10. desember 2026 kl. 23:47:52 UTC. Den eksisterende grenen hadde én egen commit som avviste synkrone læringskall, men ingen planlegger som kalte den nye ukentlige inngangen.

## Produksjonsbaseline

Leseoperasjoner i Render 11. desember 2026. Tall for databasebruk gjelder relasjoner og indekser. Render-disken inkluderer også andre databasefiler.

| Måling | Verifisert |
| --- | --- |
| Læringsevalueringer | 745 |
| Undertrykte gjentakelser av risikoforslag | 336 |
| Ledelsesrapporter | 97 |
| Hendelser om risikoforslag | 27 |
| Hypoteser, Challenger-start, skyggetester opprettet | 6 av hver |
| Godkjenninger og endringer | Læringsauditloggen har ingen godkjenningshendelser. Autoritativ parameterstyring har to anvendte endringer med kilden `LEARNING_APPROVAL`, begge for maksimal posisjon. Ett posisjonsforslag venter. |
| Gjeldende minste investeringsscore | 73 i autoritativ Autonomi-konfigurasjon |
| Læringsbilder | 284 dokumenter, 255 462 116 logiske byte, dvs. 243,6 MiB. Øyeblikksbildet i oppdraget oppga 286. |
| Bilder per motor | Autonomi 135 (139,2 MB), Autonomi-univers 57 (97,7 MB), Super Portfolio 92 (18,6 MB) |
| Eldre eksperimentring | 8 131 894 logiske byte |
| Eldre OOM-breadcrumbs | 109 457 rader med 62 661 973 lagrede payload-byte. Inngår i historikk som bevares. |
| Kildeprøve for ny replay | Fem nyeste NOK-forberedelsesdokumenter hadde kandidater. Ingen av de fem hadde en komplett verifisert øktplan eller referanser for det strenge kildemanifestet. |
| Databasestørrelse | 3 892 098 751 byte eller 72,50 % av 5 GiB |
| To største relasjoner | Ca. 527 710 + 518 995 levende rader ifølge PostgreSQL-estimat |
| Obligatorisk kveld 10. desember | Planlagt 21:00 UTC. Rapport `MI-20261210-221645` ble sendt 11. desember 00:12:23 UTC, 192 min 23 sek forsinket. Tidligere forsøk ble stoppet av rapportutløp etter henholdsvis 95 og 96 minutter. |

Kilder er `app_jsonl_store` for `controlled_learning/audit.jsonl`, den styrte parameterposten og historikkindeksen i `app_kv_store`, samt `market_intelligence/job_history.json`. Render-loggene viser at observasjonsvedlikeholdet var en synkron schedulerfase. De målte fasene etter 22:53 UTC brukte rundt ett til tre sekunder i de inspiserte kjøringene. Koden før endringen viser også en tvungen parameterkjøring fra orkestratoren og en ventende skyggeprosess i scheduler. De observasjonene alene fordeler ikke de 192 minuttene på årsaker.

## Arkitektur og gjenbruk

| Komponent | Rolle |
| --- | --- |
| `autonomous_portfolio`, `autonomous_orchestrator`, `market_intelligence` | Produserer ordinære beslutninger, rapporter og journaler. Synkrone opsjonelle evalueringer fjernet. Daglige handels- og stoppregler fortsetter i motorene. |
| `learning_observation_engine`, `services/learning_position_outcomes`, `learning_cost_reference` | Måling av faktiske observasjonsutfall og benchmark. Kjøres fortsatt på egen cron hvert 30. minutt. Foreløpig observasjonsanalyse kvalifiserer ikke en parameter. Eldre Autonomi- og Super Portfolio-research med staging-audit kjøres i den isolerte arbeideren etter observasjonsmåling når budsjettet tillater det. |
| `learning_runtime`, `learning_experiments`, `backtesting_engine`, `replay_contract`, `replay_engine` | Tidligere arkiv, research og beslutningsreplay beholdes. Shortlist-, merkesimulerings- og beslutningsreplay alene mangler fullstendig netto NOK-proveniens. |
| `services/restart_trading`, `portfolio_accounting`, `trading_costs` | Den ordinære Autonomi-algoritmen kjører mot egne minnekopier av en verifisert NOK-kladd, med samme fondsbalanse, fill-regler, valuta og kostnadsmodell. Ledgeren er deterministisk og brukes for begge armer. |
| `learning_parameter_registry`, `learning_replay_evidence`, `learning_evidence` | Konservative varianter, opptakskrav, parvis evaluering og beslutningsgrenser. |
| `tools/learning_shadow_worker.py --weekly`, `learning_worker_scheduler` | Isolert evaluerings- og leveringsprosess. Eksisterende arbeider beholder sin historiske manuelle inngang. |
| `autonomy_parameter_governance` | Eksplisitt godkjenning, avslag, utsettelse, audit og tilbakeføring. Ingen scheduler skriver produksjonsparametere. |
| `ui/learning_control_center`, `learning_weekly_report` | Kontrollsenteret på eksisterende Læringsportefølje-rute og én beslutningsrapport per uke. |
| `storage_retention`, `storage_service`, `safe_database_maintenance` | Autoritativ PostgreSQL, policy og eksisterende online VACUUM/ANALYZE beholdes. |

Tidligere trinn fremmet hypoteser fra felles porteføljestatistikk og tolererte frosne merkekurser. Samme utfall kunne utløse gjentatte forslag, og trinnene dokumenterte ikke uavhengig endringseffekt. Autonomi-universet ble kopiert etter at produksjonskjøringen allerede var publisert. NOK-forberedelse ble kopiert på nytt til et scenario uten netto kostnader. Super Portfolio oppdaterte både en voksende ring og et separat komprimert arkiv.

## Parameter og metode

Registeret viser produksjonsverdien, to strammere eller nærliggende varianter, datakrav, siste forsøk og årsak til blokkering. Det inkluderer inngangsscore, datakvalitet, risikoscore, stop-loss, trailing stop, take-profit, exit-score, posisjons- og sektorgrense, antall posisjoner, reserve, verdifall, daglig tapsgrense, gjenkjøpspause, stagnasjon og kontantvurdering. Grensene bindes til aktiv verdi. Replay endrer én parameter per forsøk. Produksjonsprofilen, strategi-ID og deploycommit er knyttet til testen. Trender, vekter, sektortilpasning, alternative regelsett og Super Portfolio står blokkert med krav til manglende adapter eller upstream-data. Probeinnstillinger, varsler og oppstartskapital er utenfor ordinær parameteroptimalisering.

Baseline blir ikke overskrevet med en ny testverdi. Den ordinære risikovakten og handlingsfullmakten endres ikke ved oppstart av arbeideren. En godkjent parameterendring bruker den autoritative parameterstyringen. Under godkjenning sjekkes gjeldende profil, bevisidentitet, alder, status, sperringer og tillatt område. Denne versjonen samler godkjent og implementert i én transaksjon. Ved tilbakeføring kontrollerer eksisterende mekanisme at ingen nyere endring overskrives.

### Kildedata og opptak

Registrer en gjennomgått historisk kildepakke én gang per versjonert produksjonsprofil med `python tools/learning_source_intake.py history PACKET DRAFT SOURCES`. Den isolerte arbeideren deler perioden i historiske vinduer, lagrer fremdrift og publiserer sammenligninger for parameterne når de er ferdige. En moden dag mates inn med `python tools/learning_source_intake.py forward SESSION SOURCES`. Inntaket matcher alle ordinære kjøringer for den dagen med kontrollsummene, kandidatgrunnlaget, utførelsesdataene og aktive innstillingene i den verifiserte NOK-journalen. Det avviser dager med blokkerte kandidater, manglende kjøringer eller økonomiske hendelser som adapteren ikke kan spille av.

`python tools/learning_replay_import.py {history,shadow} PARAMETER PACKET DRAFT SOURCES` er fortsatt tilgjengelig for isolert research. Standardkjøringen utfører replay og viser en kvittering. `--publish` lagrer kompakte parvise resultat. Bruk autoritativ produksjonsprofil og eksakt deploycommit i kildemanifestet. Kjør den eksterne importøren med `SOURCE_COMMIT` satt til den verifiserte commitverdien dersom den kjøres utenfor Render. Under utvikling brukes isolert lagring. Den som klargjør input må verifisere at normaliserte verdier samsvarer med de arkiverte kildedokumentene.

- `DRAFT` er en validert, kontantbasert NOK-kladd fra det eksisterende arkiv- og åpningstrinnet. Første historiske beslutningspunkt kan være eldre enn kladden. Replay bygger i så fall en eksplisitt kontantåpning i privat minne med referanse til godkjent kladd, samme kapital og en egen simulert åpningstid. Den opprinnelige kladden blir stående, og produksjonsstyringen avviser research-åpningen.
- `PACKET` inneholder `strategy_id`, `config_sha256` og sorterte `sessions` og `expected_sessions` fra den arkiverte kalenderen. Hver økt inneholder dato, kildefingeravtrykk, regime klassifisert før første beslutning og en liste over alle forventede beslutningstider. For hvert tidspunkt kreves et komplett beslutningspunkt med kildebelagte kandidater, rå kurser, venue og volumer målt før beslutningen. `source_refs` peker til innholdsadresserte dokumenter i `SOURCES` for kalender, univers, kurser, FX, kostnader, slippage, selskapsbegivenheter, likviditet, beslutninger og avslutningsgrunnlag. Importøren verifiserer filhashene og den normaliserte kontrakten. Kilden `decision_inputs` skal være et JSON-manifest med kontrakt `learning-2/decision-source-v1` og et `sessions`-oppslag fra dato til `cycle_times`, `cycle_data_sha256` og `coverage`.
- Behold filene i det godkjente kildelageret. Rapport og database refererer til dem ved hash. Nye aktivt testede økter må ha tilstrekkelig punkt-i-tid-dekning. Avnoteringer og samtidige universgrenser må dokumenteres av kilden. En eksisterende beholdning krever ferske data. Replay aksepterer høyst én prosent av dokumentert volum på en fill. Avkastningen bruker beregnede, tydelig modellerte utførelser med kildedokumentert pris, valuta, kurtasje og slippage.
- Denne adapteren avviser økter med selskapshendelser inntil erstatningshistorikken kan behandle kontrafaktisk rett til utbytte og split. NOK-ledger støtter hendelsene for ordinære kontoer. Det er en annen operasjon enn å tilordne dem til alternative historiske posisjoner.
- Verifiserte, foreløpige, ufullstendige, ugyldige og dupliserte datapunkter får egne opptaksteller. Et datasett med avviste økter kvalifiserer ikke som komplett. Rett kilden uten å publisere nye kopiresultater for samme feil. Historisk holdout låses per strategi og konfigurasjon. Aktiv kø er begrenset til én inputreferanse per parameter og én manuell bestilling. Pakkefiler kan arkiveres utenfor databasen. Foreløpige og ugyldige økter får ingen ny aktiv databasejobb.

Arbeideren leser en kompakt verifisert journalstatus automatisk og viser fremdrift og eksakt manglende handelsdag. Felles sesjonsdokumenter lagres én gang for alle parametere under kontrollsum. Ved arkiverte NOK-hendelser lagres bare referanser til journalpayload, tidspunkt og de ekstra kildefeltene. Replay bygger opp originalt innhold igjen og validerer både journalens hendelseshash og beslutningsbanens hash. Ferdige Champion-, Challenger- og sensitivitetsarmer sjekkpunktes hver for seg, så lange sammenligninger kan fortsette neste gang uten å spille ferdige armer om igjen. Selve NOK-replayen holder de fullstendige beslutningsdataene som kontrollsumreferanser i privat minne. Ett replay-sjekkpunkt, 96 MiB kildebudsjett, 4 MiB per dokument og 240 fremoverdager per kildeplan avgrenser aktiv behandling og lagring. Etter to avbrudd i samme del oppgis et ressursavslag. Eksisterende historie beholdes.

En uavhengig produsent må fortsatt levere gjennomgåtte kildebeskrivelser for fullt univers, selskapsbegivenheter og likviditet ved beslutningstid. NOK-journalen dokumenterer hva som ble brukt i faktisk simulert utførelse, men har ikke disse fullstendige markedsdatasettene. Uten dem blir ingen ny godkjennbar anbefaling publisert.

### Statistikk og fremovertest

Tre påfølgende historiske perioder à 40 økter kjøres fra samme kontantåpning. Kandidatverdiene fryses før historisk gjennomgang og velges ikke på holdout. Minst 20 helt lukkede handler i hver arm i hver periode motvirker resultater dominert av enkeltposisjoner. Forvent minst 160 kvalifiserte økter med fremovertest, og dokumenter manglende grunnlag dersom det tar lenger tid. Tersklene er konservative minstekrav og garanterer ingen statistisk styrke. Korte historikkperioder, langsom omsetning og få regimer blokkerer testen.

Resultatet oppgir sammensatt nettoavkastning, største verdifall, Sharpe og Sortino med nullreferanse, Profit Factor, expectancy, treff, gjennomsnittlig gevinst og tap, handler, kontantutnyttelse og kostnader. Udefinerte forhold rapporteres som manglende verdier. Parvise øktdifferanser bruker deterministisk femøkt-blokkbootstrap og Bonferroni-grense over registerets mulige varianter og sammenligninger. Minst to regimer må ha ti økter. Ingen observerte regimer kan ha negativ gjennomsnittlig meravkastning, og gjeldende nabo i testområdet må støtte funnet. Økt verdifall avviser den historiske varianten. Alle historiske perioder og én separat, moden skyggeperiode må støtte vurdering. Sensitivitetsanalysen og verdifallsfilteret er beskrivende og dekker ikke alle mulige avhengighetsstrukturer.

En fremovertest får bare ta inn økter med observasjoner etter at årsaken til å teste ble lagret. Den bruker de fastsatte parameterne og samme kladd. Arbeideren låser de første 40 fullstendige handelsdagene etter den historiske vurderingen, viser fremdrift etter hvert som verifiserte dager kommer inn og kjører replay automatisk når hele vinduet har modnet. Et hull i kalenderen kan ikke erstattes med en senere dag. Dette er en samlet fremovertest med de nye dagene som kilde, ikke en konto som kjører ved hver produksjonsordre.

## Drift, rapporter og ressursbruk

Egen Render-cron `aksje-app-learning` med separat container. Den starter kl. :07 og :37 UTC, mens full ordinær parameterkjøring er forfalt søndag 06:00 Europe/Oslo. Innhenting tillates de neste tre kalenderdøgnene. En startet uke kan gjenopptas fra sist fullførte parameter. En ny uke erstatter utløpt arbeid. Manuell bestilling går til samme arbeider uten å telle som en ny ukentlig rapport. PostgreSQL-advisory lock gir én arbeider og forhindrer samtidige publiseringer av input. CPU-budsjett 100/105 sekunder, adressegrense 1 280 MiB, veggklokke 150 sekunder med fem sekunder for kontrollert avslutning. Den ukentlige sammenligningen har et 45-sekunders mykt budsjett per forsøk. Manuell, lokal import har eget budsjett og kan kjøres uten publisering.

Læringsarbeideren skriver rutinemessige fasebeskjeder til Render-logg og beholder kompakt status i sin egen lagring. Den overskriver ikke schedulerens siste OOM-markør eller utvider den eldre OOM-strømmen. Kjøringen lagrer kompakt månedsstatus, antall kvalifiserte par, avslag, forslag, godkjenninger, CPU, minne, tid og databasevekst. CPU og RSS gjelder siste workerforsøk. Anslått 30-dagers vekst krever to målinger med minst ett døgn imellom og må tolkes som en trend, ikke faktisk Render-diskbruk. Etter en Learning 2.0-godkjenning sammenlignes 20 observerte, flytjusterte NAV-punkter på hver side av endringen. Før/etter-målet viser observert utvikling og er følsomt for markedsendringer. Ingen slik effekt er verifisert i produksjon.

Uke-PDF bruker fast rapport-ID og vedvarende token. Varsel sendes etter at rapporten er lagret. Ved kjent avvisning kan samme rapport forsøkes igjen. Ved usikkert leveringsutfall fryses ny sending for å unngå dobbeltvarsel. Ved første utrulling under en uke med allerede levert historisk rapport gjenbrukes den eldre rapporten og varselkvitteringen for den uken. PR #229 sin obligatoriske rapportgjenoppretting ligger utenfor dette løpet.

## Lagring, migrering og rollback

- Produksjonsresultater og audit er kritiske. Godkjent evidens, testresultater, eldre replay og indeksreferanser er revisjonsgrunnlag. Eksperimentringen er arkiverbar, med fortsatt eldre fallback. Autoritative repetisjoner er reproduserbare fra eksisterende kjørings- eller forberedelsesreferanser. Ukvalifiserte gross-mark universkopier publiseres ikke lenger for Autonomi; full univershistorikk kan derfor ikke rekonstrueres fra den kompakte kjøringsreferansen alene.
- Behold `controlled_learning/experiment_frames.json` og alle gamle bilder. Super Portfolio sin nye kanoniske ramme brukes av staging-auditen sammen med eldre ring. Nye tester lagrer kompakte parvise resultater under hash og refererer kildedata fremfor å legge flere hele universkopier i databasen. To reviderte pakker kan dele historisk resultatgrunnlag. Evidensbudsjett 32 MiB, maks 2 MiB per inputresultat. Samme økt og samme bildedata kan dedupliseres. Nye handelsøkter beholder identiteten.
- Før/etter kan måles per gjennomført autonomisøk, ordinær Autonomi-kjøring og Super Portfolio-kjøring. Baselinefordelingen over indikerer at bortfall av de to Autonomi-kopikategoriene kan fjerne en stor del av nye historiebilder ved sammenlignbar aktivitet. Sikt mot 80 % færre gjentatte/midlertidige byte over fire sammenlignbare uker. Resultatet måles etter utrulling og er ikke en lagringsbesparelse som allerede er verifisert.
- `python tools/learning_archive_plan.py --limit 10` viser første 10 sorterte rader fra cursor, klassifisering, logiske byte, PostgreSQLs lagrede payload-størrelse og hash. Fortsett med `--after` fra siste cursor. Bruk `--archive NY_FIL.gz` med eksplisitt valgt destinasjon. Kjør `--restore-files NY_FIL.gz NY_MAPPE` og behold rapportert hash og kontrollert tilgang. Arkivkopien verifiseres også ved opprettelse, og gjenoppretting skriver eksakte rå JSON-byte i ny mappe. Oppbevar kvitteringene som audit. Teknisk mellomdata i lokale jobber kan utløpe i henhold til miljøets ordinære rotasjon. Produksjonshistorikk slettes ikke. Fysisk frigjøring fra denne operasjonen er 0 byte. Gjeldende `PRESERVE_ALL_HISTORY`, trygg VACUUM og ANALYZE beholdes.
- Revisjonsgrunnlag for ufullstendige eller foreldede poster kan flyttes ut som verifisert kopi. Fjerning av en eldre samling krever dokumentert full migrering for alle forbrukere, eiergodkjenning og en gjeldende policy som tillater det. Ingen slik sletting inngår i leveransen.
- Før godkjent utrulling, pek den separate cron-tjenesten mot de samme godkjente databasereferansene, NOK-installasjonsidentiteten og Pushover-oppsettet. Kontroller at aktivering av cron og applikasjonscommit samordnes så eldre uke-PDF ikke genereres parallelt. Sjekk obligatoriske rapporter, workerstatus, PDF/token og testdekning før publisert status. Tjenesten har automatisk deploy slått av.
- Ved tilbakerulling, stans lærings-cron og gå tilbake til godkjent appcommit. De nye nøklene er additive. Behold dem som audit. En parameter som operatøren allerede har endret, håndteres med ordinær parameter-rollback. Gjenoppretting av eldre artefakter testes fra kontrollsummert arkiv i isolert miljø.

## Gjenstående produksjonsverifisering

Kvalifiserte historiske og fremtidige datakilder, innsamling før kvalifisering, reell dokumentert nytte etter produksjonsgodkjenning, fireukers lagringsmåling og obligatoriske rapportlatenser under faktisk belastning. Produksjonsbaselinen ble målt skrivebeskyttet. Den nye koden ble ikke kjørt mot produksjon og har ingen aktiverte produksjonsforslag.
