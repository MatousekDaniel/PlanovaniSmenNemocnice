# Plánování služeb lékařů

## Spuštění v PyCharmu

Otevřete složku projektu a spusťte `app.py` tlačítkem Run. Aplikace používá jen standardní knihovnu Pythonu (Tkinter, multiprocessing, JSON, CSV); nic se neinstaluje. Spouštějte ji přes `app.py`, protože Windows používá režim multiprocessing `spawn`.

Při prvním spuštění aplikace vytvoří vedle programu soubory `zamestnanci.json`, `kvalifikace.json` a `pozadavky.json`. Všechny mají stejný obal: `schema_version` a seznam `items`. Každá změna konfigurace se ihned uloží. `provoz.txt` uchovává časové záznamy aplikace i mezi spuštěními. Během běhu smí stejnou datovou složku používat jen jedna instance programu.

## Postup

1. Období vyberte kalendářem u polí Od a Do. Může začít a skončit kterýmkoli dnem; koncové datum musí být stejné nebo pozdější než počáteční.
2. Na kartě **Kvalifikace** vytvořte používané kvalifikace.
3. Na kartě **Lékaři** přidejte zaměstnance. Kvalifikace vybírejte v nabídce a přidávejte tlačítkem. Dny bez noční vybírejte kalendářem; lze označit více dnů najednou. Nedostupnost se zadává kalendářem po jednom dni a následným uvedením důvodu. Vztahy zadejte jmény oddělenými čárkou a vyplňte minimum/maximum služeb za celé období. Nechte pole maxima prázdné, pokud limit není.
4. Na kartě **Potřeba směn** stiskněte **Vygenerovat prázdné dny období**. Potom vyberte řádek a nastavte datum, celkový počet lékařů na směně a tabulku požadovaných kvalifikací. Každý řádek tabulky má kvalifikaci a minimální počet lékařů, kteří ji musí mít.
5. Zvolte počet procesů, režim `ALL`, `LIMIT` nebo `TIMEOUT` a stiskněte **Spustit**. U LIMIT zadejte počet řešení, u TIMEOUT počet sekund.
6. **Pauza**, **RESUME**, **Restart** a **Ukončit výpočet** lze použít za běhu. Výsledky lze exportovat do CSV na kartě **Výsledky a log**.

## Pravidla a výpočet

- Směna je denní nebo noční. Jeden zaměstnanec nemůže pracovat dvakrát v tentýž den.
- Po noční nesmí tentýž lékař následující den na denní.
- Data v nedostupnosti a v seznamu dnů bez nočních jsou nepřípustná. Důvod nedostupnosti se uloží pro vysvětlení uživateli, plánovač jej nevyhodnocuje.
- `Nesmí pracovat s` zakazuje společnou směnu. `Musí pracovat s` vyžaduje, aby každý výskyt daného lékaře sdílel stejnou směnu s uvedeným kolegou. `Může pracovat jen při přítomnosti někoho z` dovoluje směnu, pokud na ní je aspoň jeden z vyjmenovaných kolegů. U vztahů pište jména přesně jako v seznamu.
- Minimum a maximum počítají všechny obsazené směny za celé období.
- První dva sloty se rozdělí na mnoho nepřekrývajících se prefixů ve sdílené frontě. Každý pracovní proces si po dokončení prefixu vezme další, takže náročné části nemusí zůstat přidělené jen jednomu procesu.
- Procesy zapisují úplné rozpisy po řádcích do samostatných JSONL souborů ve složce `vysledky/beh_...`; `metadata.json` obsahuje mapování identifikátorů lékařů na jména. Do GUI posílají jen vzorek a průběžné počty; okno tak nemusí vykreslovat každý nalezený rozpis. CSV export načítá všechny soubory daného běhu.
- Částečné rozpisy se průběžně kontrolují na dosažitelnost minimálního počtu služeb a kvalifikací pro aktuální směnu; větve, které už pravidla splnit nemohou, se ukončí dřív.
- V režimu ALL se kandidáti zkoušejí v přímém pořadí bez opakovaného třídění v každém kroku. LIMIT a TIMEOUT dávají při výběru přednost lékaři s menším počtem přidělených směn; při shodě rozhoduje pořadí zaměstnanců.
- Kvalifikace se kontrolují po sestavení celé směny. Požadovaný počet se ověřuje samostatně pro každou kvalifikaci; lékař s více kvalifikacemi může splnit více požadavků současně.
- `ALL` může vytvořit velmi mnoho výsledků a zaplnit disk ve složce `vysledky`; pro velké případy použijte LIMIT nebo TIMEOUT. TIMEOUT měří skutečný uplynulý čas včetně pauzy.
- Změny konfigurace během výpočtu se ukládají pro další výpočet. Běžící výpočet dokončuje snímek konfigurace vytvořený při stisku Spustit; pro nové podmínky použijte Restart.

Jde o školní model omezení, ne o kontrolu skutečných pracovněprávních pravidel. Aplikace zatím neoptimalizuje preference ani neposkytuje automatický důkaz neřešitelnosti; úplnost režimu ALL plyne z prohledání všech rozdělených větví, pokud výpočet necháte doběhnout.

## Příklady struktury JSON

```json
{
  "schema_version": 1,
  "items": [
    {
      "id": "interni-identifikator",
      "name": "Adam",
      "qualifications": ["Chirurgie"],
      "no_night": ["2026-12-30"],
      "unavailable": {"2026-12-31": "dovolená"},
      "cannot_with": [],
      "must_with": [],
      "can_with": [],
      "min_shifts": 0,
      "max_shifts": 12
    }
  ]
}
```

Kvalifikace používají položky `{"name": "Chirurgie"}`. Požadavek směny používá například `{"date": "2026-12-28", "shift": "denni", "count": 3, "qualifications": [{"name": "Chirurgie", "count": 2}, {"name": "Intenzivní medicína", "count": 1}]}`. To znamená tři lékaře celkem, z nichž nejméně dva mají chirurgii a nejméně jeden intenzivní medicínu.
