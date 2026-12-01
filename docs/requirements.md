# Mój Portfel – wymagania MVP

Dokument powstał na podstawie wywiadu z właścicielem projektu (30.11.2026). Opisuje **co** budujemy i **jak liczymy**.
Zasady obliczeń w sekcji 5 są wiążące: zmiana którejkolwiek z nich wymaga aktualizacji tego dokumentu i testów.

## 1. Cel i forma

- Prywatna platforma (jeden użytkownik) do monitorowania portfela inwestycyjnego, wzorowana funkcjonalnie na myfund.pl.
- Hosting: **Render (darmowy plan)**, jeden serwis Docker (backend FastAPI serwujący zbudowany frontend React).
- Logowanie: **jedno hasło**, zakładane przy pierwszym uruchomieniu (przechowywane jako hash scrypt).
- Interfejs: **polski**.

## 2. Konta i portfel

- Konto = fizyczne konto u brokera: `broker` (XTB / IBKR / ręczne), `typ` (zwykłe / IKE / IKZE), waluta główna.
- XTB: osobne konta per waluta (PLN, USD, EUR, …). IBKR: konto wielowalutowe; obsługujemy wiele kont IBKR.
- **Wszystkie konta agregowane są do jednego portfela.** W widokach można filtrować podzbiór kont.
- Waluta prezentacji: PLN (domyślnie), USD, EUR – przełączana w locie, wszystkie przeliczenia historyczne po kursie z dnia zdarzenia.

## 3. Instrumenty i dane rynkowe

- Klasy: akcje, ETF, ETN, CFD (+ gotówka). Akcje ułamkowe – tak.
- Giełdy: dowolne notowane w Yahoo Finance (USA, cała Europa, Tajwan, Chiny, HK, Japonia, …). Symbole brokerów mapowane
  automatycznie na symbole Yahoo, z możliwością ręcznej korekty i weryfikacji.
- **Źródło danych: Yahoo Finance** (ceny i kursy walut), zapasowo **Stooq** (opcjonalny klucz `STOOQ_API_KEY`).
  Ze Stooq bierzemy bieżące kursy wszystkich symboli, ale historię tylko walut i indeksów – historia akcji/ETF
  w Stooq jest domyślnie skorygowana o dywidendy, co zawyżałoby wynik.
  Notowania bieżące **co 15 minut**, ale **tylko w trakcie sesji danej giełdy** (+20 min na kurs zamknięcia).
- Co jest pobierane (oszczędnie): instrumenty z ilością ≠ 0, wybrane benchmarki i kursy używanych walut.
  Instrumenty sprzedane – historia tylko do daty ostatniej operacji, pobrana jednorazowo. Historia dzienna –
  jedno zapytanie na symbol po każdej zakończonej sesji. Kursy bieżące – zbiorczo (do 40 symboli w zapytaniu).
- Ochrona przed blokadą Yahoo: odcisk przeglądarki Chrome (curl_cffi), ciasteczko sesji + token crumb,
  ponowienia z odczekaniem, po serii odmów 429 przerwa 30 min i przejście na Stooq.
- Godziny sesji (czas lokalny giełdy, weryfikacja 12.2026): NYSE/Nasdaq 9:30–16:00; GPW 9:00–17:05 (notowania
  ciągłe do 16:50 + fixing); Xetra 9:00–17:35; LSE 8:00–16:35; Euronext (Paryż, Amsterdam, Bruksela, Lizbona)
  9:00–17:35; SIX 9:00–17:35; Mediolan/Madryt 9:00–17:35; TWSE 9:00–13:30; Szanghaj/Shenzhen 9:30–11:30 i
  13:00–15:00; Hongkong 9:30–12:00 i 13:00–16:10; Tokio 9:00–11:30 i 12:30–15:30 (od 5.11.2024); forex od niedzieli
  17:00 do piątku 17:00 (Nowy Jork). Święta: wykrywane automatycznie (brak dzisiejszego notowania po 45 min sesji).
- Ceny historyczne: **dzienne zamknięcia niekorygowane o dywidendy** (dywidendy pochodzą z rzeczywistych operacji – brak
  podwójnego liczenia). Yahoo koryguje zamknięcia o splity, dlatego ceny są „odkorygowywane” na podstawie zdarzeń split
  z Yahoo, a zmiana ilości akcji pochodzi z operacji brokera.
- Notowania w podjednostkach (GBp, ZAc, ILA) przeliczane na jednostkę główną (÷100).
- Instrument bez notowań w Yahoo → cena ręczna (do rozbudowy).
- CFD: wartością pozycji jest niezrealizowany wynik, nie wartość nominalna (gotówka nie jest pobierana przy otwarciu).

## 4. Import operacji

| Broker | Plik | Uwagi |
|---|---|---|
| XTB | eksport historii konta z xStation (xlsx) – arkusze *Cash operations*, *Open positions*, *Closed positions* | 1 plik = 1 konto (waluta); historia 2–3 lata; PL i EN |
| IBKR | Activity Statement (CSV) | wiele plików / okresów, nakładające się zakresy |

Wymagania:

1. **Dwa kroki: podgląd → zatwierdzenie.** Podgląd pokazuje rozpoznane operacje, duplikaty, wiersze nierozpoznane
   i wynik uzgodnienia.
2. **Brak cichych błędów:** nierozpoznany typ wiersza = błąd importu widoczny w podglądzie (nigdy nie jest pomijany po cichu).
3. **Deduplikacja:** ID transakcji brokera; gdy brak – odcisk (konto, data/czas, typ, symbol, ilość, kwota) + numer
   wystąpienia identycznych wierszy w pliku. Import przyrostowy z nakładającym się zakresem dat nie dubluje operacji.
4. **Uzgodnienie:** po imporcie porównujemy wyliczone ilości pozycji (i saldo gotówki, gdy plik je podaje) ze stanem
   w raporcie brokera. Niezgodność → import oznaczony „do wyjaśnienia”, wymaga świadomej akceptacji.
5. Każdy import można wycofać (usuwa wszystkie operacje z danej paczki).
6. Ręczne dodawanie / edycja / usuwanie operacji.
7. Obsługiwane zdarzenia: kupno, sprzedaż, wpłata, wypłata, przelew między kontami, dywidenda, podatek u źródła
   (i jego korekty), odsetki (i podatek od odsetek), prowizje i opłaty, przewalutowanie, split / reverse split,
   zmiana tickera / fuzja (zdarzenia korporacyjne), zamknięcie CFD (wynik), swap CFD, transfer papierów.

## 5. Zasady obliczeń (wiążące)

### 5.1 Pozycje i koszt
- Koszt nabycia: **FIFO per konto** (zgodnie z polskimi przepisami); dodatkowo prezentowana średnia cena zakupu.
- Koszt zawiera prowizję. Koszt w walucie prezentacji = kwota rozliczenia × kurs z dnia transakcji
  (dla konta XTB w PLN kupującego akcje w USD kosztem w PLN jest faktycznie pobrana kwota PLN).
- Split / reverse split: ilości lotów skalowane, koszt i daty nabycia zachowane. Zmiana tickera / fuzja: loty
  przenoszone na nowy instrument z zachowaniem kosztu i dat.
- Wynik niezrealizowany rozbijany na **efekt ceny** i **efekt waluty**.

### 5.2 Przepływy zewnętrzne
- Przepływ zewnętrzny = wpłata, wypłata, przelew (między kontami lub z banku), transfer papierów (po wartości rynkowej).
- Przelewy między własnymi kontami sumują się do ~0 na poziomie portfela, a przy filtrze pojedynczego konta są
  poprawnie traktowane jako przepływ.
- **Przełączniki „licz w wyniku”**: dywidendy (z podatkiem u źródła), odsetki (z podatkiem), opłaty, CFD.
  Wyłączenie kategorii = jej zdarzenia gotówkowe traktujemy jak przepływ zewnętrzny (nie wpływają na stopę zwrotu
  ani na zysk), a dla CFD dodatkowo pomijamy niezrealizowany wynik.
- Wszystkie wyniki **przed podatkiem Belki** (podatek u źródła od dywidend jest kosztem, o ile dywidendy są liczone).

### 5.3 Stopy zwrotu (okres [t0, t1], waluta prezentacji)
- `V(t)` – wartość portfela na koniec dnia, `F(t)` – suma przepływów w dniu t (wpłata > 0).
- **Zysk** = `V(t1) − V(t0) − ΣF`.
- **MWR (domyślna)** = XIRR z przepływów: `−V(t0)` w t0, `−F(t)` w dniu t, `+V(t1)` w t1.
  Dla okresów ≤ 365 dni pokazujemy stopę za okres (nieannualizowaną), dla dłuższych – annualizowaną (oraz skumulowaną).
- **TWR** = iloczyn dziennych stóp `r(t) = V(t) / (V(t−1) + F(t)) − 1` (przepływ na początek dnia). Dni z
  mianownikiem ≤ 0 pomijane. Annualizacja jak w MWR.
- **Prosta stopa zwrotu** = `Zysk / (V(t0) + ΣF)` (wariant „a” – względem wpłat netto). Brak wyniku, gdy mianownik ≤ 0.

### 5.3a Tryb „bez efektu walutowego” (Analiza)
Stopa dnia t liczona przy kursach walut z dnia t−1: `r(t) = Σ_waluty składnik_lokalny(t) × kurs(t−1) / (V(t−1) + F(t)) − 1`
(zmiana kursu w dniu t pominięta), dni łączone w ciąg; z tych stóp i rzeczywistych przepływów budowana jest ścieżka
wartości, na której liczone są MWR / TWR / prosta. Benchmarki – w swojej walucie. Zamrożenie kursów na jednym poziomie
odrzucono: dawało sztuczny skok w dniu zakupu papieru w obcej walucie za PLN.

### 5.4 Statystyki (na dziennym indeksie TWR, dni robocze, 252 dni/rok)
Wybrana metoda (MWR / TWR / prosta) dotyczy: stopy za okres i rocznej, maksymalnego obsunięcia (na ścieżce
„1 + skumulowana stopa”), wykresu obsunięć, stóp miesięcznych i rocznych (każdy miesiąc liczony tą metodą osobno),
najlepszego/najgorszego miesiąca. Zmienność, Sharpe, Sortino, beta – zawsze z dziennych stóp TWR.
CAGR, maksymalne obsunięcie (z datą szczytu, dołka i odrobienia), zmienność roczna, Sharpe, Sortino (stopa wolna od
ryzyka konfigurowalna, domyślnie 4% r/r), beta i korelacja z benchmarkiem, najlepszy / najgorszy miesiąc, macierz
miesięcznych stóp zwrotu.

### 5.5 Benchmarki
- Lista największych indeksów (S&P 500, Nasdaq 100, Dow Jones, MSCI World/ACWI przez ETF, Euro Stoxx 50, DAX,
  FTSE 100, CAC 40, Nikkei 225, Hang Seng, Shanghai Composite, TAIEX, WIG20 przez ETF) + dowolny symbol Yahoo.
- Benchmark przeliczany na walutę prezentacji.
- **Symulacja „te same wpłaty w benchmark”**: każdy przepływ portfela kupuje/sprzedaje jednostki benchmarku w tym samym
  dniu; porównujemy wartość i MWR.

## 6. Widoki MVP
Pulpit (wartość, zmiana dzienna, zysk, MWR/TWR/prosta za okres, wykres wartości vs wpłaty), Pozycje (otwarte
z rozbiciem cena/waluta; zamknięte z wynikiem zrealizowanym), Operacje (lista + ręczna edycja), Import (podgląd,
uzgodnienie, historia, wycofanie), Dywidendy (historia, sumy miesięczne/roczne), Struktura (klasa, waluta, kraj,
sektor, konto), Analiza (statystyki, obsunięcia, macierz miesięczna, benchmarki), Instrumenty (mapowanie Yahoo), Ustawienia.
Okresy: 1D, 1T, 1M, 3M, 6M, YTD, 1R, 3R, 5R, MAX, własny.

## 7. Poza MVP
PIT-38 / raport podatkowy (model danych gotowy: FIFO per konto, kursy NBP z dnia poprzedzającego – do dodania),
ceny z alternatywnych źródeł (Stooq), Flex Query IBKR, opcje/futures, alerty.

## 8. Weryfikacja na prawdziwych plikach (12.2026)
Zweryfikowano na eksportach 3 kont XTB (PLN, USD, EUR; historia od 07.2024) i Activity Statement IBKR (12.2025–11.2026):
wszystkie pozycje (14) i salda gotówki w 6 walutach zgodne z raportami brokerów co do jednostki / grosza,
średnie ceny zakupu zgodne z XTB. Ustalenia:
- XTB: arkusze „Cash Operations / Open Positions / Closed Positions”, waluta konta tylko w nazwie pliku,
  wiersz „Total” = saldo gotówki, typy m.in. „Stock sell”, „SEC fee” (0,00), „Correction”, „Close trade”, „Swap”;
  komentarz z tickerem lub bez; ten sam ticker jako akcja i CFD (osobne instrumenty); ETF-y z LSE notowane w USD –
  waluta wyznaczana z transakcji, potem z Yahoo; eksport wymaga czytania arkusza bez trybu read_only.
- XTB CFD: zamknięte pozycje nie podają wartości kontraktu – wynik CFD ujmowany w dniu zamknięcia (z operacji gotówkowych).
- IBKR: sekcja „Transaction Fees” jest informacyjna (opłata zawarta już w Comm/Fee transakcji);
  „Return of Capital” ujmowany jako dywidenda z ostrzeżeniem (IBKR obniża o niego koszt nabycia).
- Przelewy z/na konta XTB nieobecne w imporcie są zgłaszane ostrzeżeniem (należy zaimportować również ich pliki).
