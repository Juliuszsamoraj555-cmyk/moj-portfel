# Mój Portfel

Prywatna platforma do monitorowania portfela inwestycyjnego (w stylu myfund.pl): import historii z **XTB** i
**Interactive Brokers**, agregacja wszystkich kont do jednego portfela, wycena z **Yahoo Finance** odświeżana co 15 minut,
stopy zwrotu **MWR / TWR / prosta**, statystyki (max drawdown, zmienność, Sharpe, Sortino, beta) i porównanie z benchmarkami.

Wymagania i **wiążące zasady obliczeń**: [`docs/requirements.md`](docs/requirements.md).

## Funkcje (MVP)

- **Import** XTB (xlsx z xStation, PL/EN) i IBKR (Activity Statement CSV) w dwóch krokach: podgląd → zatwierdzenie.
  - deduplikacja (ponowny lub nakładający się import nie dubluje operacji),
  - **uzgodnienie** wyliczonych pozycji i gotówki ze stanem w raporcie brokera; niezgodność blokuje import do świadomej akceptacji,
  - nierozpoznane wiersze zgłaszane jako błędy, nigdy pomijane po cichu,
  - wycofanie całego importu jednym kliknięciem.
- Konta zwykłe, **IKE, IKZE**, wiele walut; ręczne dodawanie i edycja operacji.
- Pozycje: FIFO per konto, średnia cena, wynik z rozbiciem na **efekt kursu i efekt waluty**, pozycje zamknięte.
- Waluta prezentacji PLN / USD / EUR – wszystko przeliczane po kursach historycznych.
- Przełączniki „licz w wyniku”: dywidendy, odsetki, opłaty, CFD.
- Analiza: TWR vs benchmarki, symulacja „te same wpłaty w benchmark”, drawdown, macierz miesięcznych stóp zwrotu.
- Dywidendy (brutto, podatek u źródła, netto), struktura (klasa, waluta, konto, kraj, sektor).
- Instrumenty: mapowanie symboli na Yahoo, wyszukiwanie po ISIN, scalanie duplikatów, cena ręczna.

## Uruchomienie lokalne

```bash
python3 -m venv .venv && .venv/bin/pip install -r backend/requirements-dev.txt
cd frontend && npm install && npm run build && cd ..
cd backend && ../.venv/bin/uvicorn app.main:app --reload
```

Aplikacja: http://localhost:8000. Przy pierwszym wejściu ustawiasz hasło.
Do pracy nad frontendem: `cd frontend && npm run dev` (proxy `/api` → port 8000).

Testy:

```bash
cd backend && ../.venv/bin/python -m pytest -q
```

## Wdrożenie na Render (plan darmowy)

1. Załóż darmową bazę PostgreSQL poza Renderem (np. [Neon](https://neon.tech) lub Supabase) i skopiuj connection string.
   Dysk darmowego serwisu Render jest ulotny (SQLite by znikał), a darmowa baza Render wygasa po 30 dniach.
2. W Render: **New → Blueprint** i wskaż to repozytorium (`render.yaml`). Podaj `DATABASE_URL`.
3. Po wdrożeniu wejdź na adres serwisu i ustaw hasło.

Uwaga: darmowy serwis Render usypia się po ~15 min bez ruchu. Notowania odświeżają się co 15 min, gdy serwis działa,
oraz automatycznie przy każdym wejściu, jeśli są starsze niż 15 min.

## Struktura

```
backend/app/services/engine.py      silnik obliczeń (FIFO, wycena dzienna, MWR/TWR, statystyki) – czyste funkcje
backend/app/services/marketdata.py  Yahoo Finance (ceny, splity, kursy walut) + cache w bazie
backend/app/importers/              parsery XTB i IBKR
backend/app/services/importer.py    podgląd, deduplikacja, uzgodnienie, zatwierdzenie
frontend/src/pages/                 widoki React
```

## Do weryfikacji na prawdziwych plikach

Parsery napisano na podstawie znanych formatów eksportów, bez prawdziwych plików. Po otrzymaniu przykładowych plików
trzeba zweryfikować nazwy typów operacji XTB, oznaczanie CFD, splity w XTB, sekcje *Corporate Actions* i *Transfers* w IBKR
(szczegóły w `docs/requirements.md`, sekcja 8).
