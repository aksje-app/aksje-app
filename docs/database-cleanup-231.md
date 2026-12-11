# Databaseopprydding og oppbevaring

Arbeidet følger Issue #231. Arbeideren har en positiv liste over driftsdata. Den ordinære `PRESERVE_ALL_HISTORY`-policyen, online VACUUM og beskyttelsen av produksjonshistorikk gjelder fortsatt.

| Kategori | Regel | Grunnlag |
| --- | --- | --- |
| `alerts/currency_alert_events_v18678a.jsonl` | Rullerende 24 timer | Brukes for den siste hendelseslisten. Aktive valutavarsler, cooldown, deduplisering og kursgrunnlag ligger utenfor loggen. Leser viser bare de siste 24 timene. Eldre databaserader slettes ved første ledige vedlikeholdstikk. Nye loggversjoner må klassifiseres eksplisitt. |
| `runtime/oom_breadcrumb_events.jsonl` | 14 dager | Operativ diagnostikk. Siste varige OOM-markør og den eksisterende overskrivbare historikkringen berøres ikke. |
| Fire eksakte `operations/*.jsonl`-strømmer i tillatelseslisten | 30 dager | Hendelsesvisning, feildiagnostikk, sporingskopier og kildehelse. Autoritative rapportkvitteringer, sporingsdokumentene og gjeldende kildehelse beholdes. |
| To `auto_test_lab/*latest.json`-kopier | Fjern ved byteidentisk kopi i kanonisk JSONL-historikk | Repositoriet har bare skrivere for de to nøklene. De redundante skriverne er fjernet. Den komplette historikkraden beholdes. |
| Learning 1.0 | Behold | 291 historiebilder med 261 057 287 logiske byte og ingen eksakte duplikater i prøven. Indeks, replay, eksport og historisk staging bruker arkivet. Ringfilen brukes fortsatt som fallback. Kontrollsummer og klassifisering kan tas ut med `tools/learning_archive_plan.py`. |
| Learning 2.0, journaler, parametere, handler og systemaudit | Behold | Ingen av nøklene kan velges av vedlikeholdsjobben. Alle øvrige replay-, simulerings- og rapportnøkler beholdes til bruk og gjenoppretting er dokumentert. |

Databasen målte 3 904 198 335 fysiske byte 11. desember 2026 kl. 16:47 UTC. Første read-only-spørring fant 111 466 utløpte FX-rader med 27 870 643 logiske byte, 81 484 eldre OOM-rader, to identiske simuleringskopier på 3 793 598 byte og øvrige utløpte driftslogger. De autoritative ettertallene føres i PR-en etter kjøring. Fysisk relasjonsstørrelse, logisk slettet nyttelast og rom frigjort for gjenbruk er forskjellige mål.

## Vedlikeholdsjobb og gjenoppretting

Render Blueprint `render-diagnostic-retention.yaml` oppretter bare den separate jobben. `DIAGNOSTIC_RETENTION_APPLY` må være eksplisitt `true`. Før aktivering kjører jobben read-only dry-run med nøyaktige lagringsnøkler, første og siste rad-ID, logiske byte, cutoff og dokumentert identisk historikk. Ugyldige tidsstempler og rader over 8 KiB holdes tilbake. PostgreSQL-tilkoblingen arves som en Render-referanse fra rapportjobben, uten lokal fallback.

Hver transaksjon låser høyst 2 000 kvalifiserte rader med `SKIP LOCKED`. Tidsbegrensningen er 250 ms for ventende låser og tre sekunder per skrivende databasesetning. Den skrivebeskyttede inventarspørringen har 12 sekunder per avgrenset indeksside. En separat vedlikeholdslås hindrer dobbeltkjøring. Jobben viker ved aktiv rapportlås, uten å overta rapportens lås. Den har 25 sekunders mykt arbeidsbudsjett, 35/40 CPU-sekunder, 384 MiB adressegrense og 60 sekunders vegggrense. Tellere og sletting committes sammen, slik at restarbeid kan tas opp igjen.

Før en historisk oppstartsrad slettes, kopieres original ID, navn, rå nyttelast og dato til et komprimert, SHA-256-adressert gjenopprettingsarkiv. Batchen leses tilbake og verifiseres byte for byte i samme transaksjon før sletting. Arkivet er en intern, tidsbegrenset tilbakeføringskopi i den autoritative databasen. Det er ikke tilgjengelig som applikasjonshistorikk. Etter 14 dager ryddes batcharkivene automatisk i egne små batcher. Den løpende TTL-en bygger ikke et nytt arkiv. Inkonsistent arkiv fører til full rollback av batchen. Isolert PostgreSQL-test gjenoppretter de opprinnelige radene med eksakte byte. Simuleringskopiene kan gjenopprettes fra den identiske og låste historikkraden.

Stans automatikk ved å sette `DIAGNOSTIC_RETENTION_APPLY=false` og deploye vedlikeholdsjobben. Ved gjenoppretting før utløp, hent de aktuelle SHA-256-dokumentene under `maintenance/diagnostic_retention_v1/archive/`, dekod med `decode_archive` og verifiser radene i isolert PostgreSQL før eventuell produksjonsgjenoppretting. Ikke gjeninnfør gamle hendelser i den aktive strømmen uten å stanse TTL. Bruk eksisterende online VACUUM, aldri VACUUM FULL i driftsvinduet.

## Vekst

Sju døgns observert inngang var rundt 37 kB per dag for FX, 897 kB per dag for gamle OOM-hendelser og 355 kB per dag for de fire driftsstrømmene. Ved tilsvarende inngang tilsvarer vinduene cirka 23 MB logisk stabil beholdning for disse strømmene, med dags- og rapportvariasjon. Uten utløp vokser de med om lag 39 MB per 30 dager. Tallene gjelder bare de klassifiserte strømmene. Frigjort PostgreSQL-plass gjenbrukes og gir ikke nødvendigvis mindre fysisk database umiddelbart.
