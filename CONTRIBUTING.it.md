# Contribuire a Install OS in USB

🇬🇧 [English version](CONTRIBUTING.md)

Grazie per l'interesse verso questo progetto. È uno strumento piccolo e in fase iniziale:
questo significa che quasi tutto è ancora aperto e che il tuo aiuto conta davvero.

Partecipando accetti di rispettare il nostro [Codice di condotta](CODE_OF_CONDUCT.it.md).

## Cerchiamo tester e collaboratori!

Aiutaci a migliorare Install OS in USB. Cerchiamo utenti Windows e Linux disponibili
a testare il software, segnalare bug, suggerire miglioramenti e contribuire allo
sviluppo del progetto open source. Non serve saper programmare in Python: dirci se
il disco è partito sul tuo computer è una delle cose più utili che si possano fare.

## Da dove iniziare

- Le issue con etichetta **[`good first issue`](https://github.com/hackinglabs-stack/install-os-in-usb/labels/good%20first%20issue)**
  sono piccole, autonome e descritte passo passo. Sono il punto di ingresso migliore.
- Le issue con etichetta **[`help wanted`](https://github.com/hackinglabs-stack/install-os-in-usb/labels/help%20wanted)**
  sono attività che ci farebbe piacere affidare a qualcuno.
- **Provare il software su hardware reale è il contributo più utile in assoluto.** Questo
  strumento scrive sistemi avviabili su dischi USB e non possiamo provare ogni portatile,
  firmware e unità. Le segnalazioni di cosa ha funzionato e cosa no — con modello e
  modalità di avvio — valgono quanto il codice.

Non serve chiedere il permesso per lavorare su una issue aperta: lascia un commento per
dire che te ne stai occupando, così si evita che due persone facciano lo stesso lavoro.

## Preparare l'ambiente di sviluppo

Richiede Python 3.11 o successivo.

```bash
git clone https://github.com/TUO-UTENTE/install-os-in-usb.git
cd install-os-in-usb
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

Avviare l'applicazione:

```bash
install-os-in-usb                # oppure: python -m install_os_in_usb
```

Eseguire i controlli che esegue anche la CI:

```bash
ruff check src tests
pytest -q
```

Entrambi devono passare prima che una pull request possa essere unita. La CI li esegue su
Ubuntu e Windows, con Python 3.11 e 3.12.

### Strumenti per piattaforma

- **Linux**: `qemu-system-x86`, `ovmf`, `squashfs-tools`, `parted`, `polkit`, `udisks2`
- **Windows**: QEMU per Windows; un terminale da amministratore per accedere ai dischi (la
  modalità offline Windows usa `diskpart`, `DISM` e `bcdboot`, già presenti in Windows)

## ⚠ Fare prove in sicurezza

Questo progetto partiziona e cancella dispositivi a blocchi. Durante lo sviluppo:

- **Non puntarlo mai su un disco che contiene dati a cui tieni.** Gli errori qui non si recuperano.
- Per la maggior parte del lavoro usa un **file di loopback** invece di un disco vero:
  ```bash
  truncate -s 32G /tmp/fake-usb.img
  sudo losetup --find --show /tmp/fake-usb.img     # es. /dev/loop0
  ```
- Oppure prova dentro una macchina virtuale con un disco USB virtuale collegato.
- Usa un disco USB reale solo per la verifica finale, e scegline uno che puoi cancellare serenamente.

Il codice che tocca i dischi deve poter essere letto e capito da solo: tieni le operazioni
distruttive in funzioni piccole, dietro una conferma esplicita, e registra nel log cosa sta
per succedere prima di farlo.

## Proporre una modifica

1. **Fai il fork** del repository e crea un ramo a partire da `main`:
   `git checkout -b fix/rilevazione-dischi-windows`
   Prefissi: `feat/`, `fix/`, `docs/`, `refactor/`, `test/`.
2. Tieni ogni pull request concentrata su una sola cosa. Diverse PR piccole vengono
   esaminate molto più in fretta di una grande. Se la modifica è ampia o architetturale,
   apri prima una issue per concordare l'impostazione ed evitare lavoro sprecato.
3. Scrivi o aggiorna i test per ciò che cambi. I test non devono richiedere un disco reale,
   privilegi di root o accesso alla rete.
4. Esegui `ruff check src tests` e `pytest -q`.
5. Apri la pull request e compila il modello. Descrivi cosa hai cambiato, perché e come lo
   hai provato (indicando l'hardware, se rilevante).

### Messaggi di commit

Una riga, all'imperativo, che spiega cosa fa il commit:

```
Corregge la rilevazione dei dischi USB su Windows quando il bus è sconosciuto
```

Un corpo più lungo dopo una riga vuota è benvenuto quando il motivo non è evidente.

### Stile del codice

- `ruff` impone formattazione e controlli; lunghezza riga 100 caratteri.
- Annotazioni di tipo nelle firme delle funzioni.
- **Commenti, docstring, nomi e messaggi di commit sono in inglese**, così che chiunque,
  ovunque, possa leggere il codice.
- L'interfaccia utente è in italiano per tutti fino alla v0.5, e i suoi messaggi stanno
  passando a un testo sorgente in inglese con la traduzione italiana
  ([#18](https://github.com/hackinglabs-stack/install-os-in-usb/issues/18)). Vedi sotto.

### Testi dell'interfaccia e traduzioni

Un **messaggio nuovo o modificato** che l'utente può leggere si scrive in inglese e
passa da `translate()`, con la traduzione italiana in
`src/install_os_in_usb/resources/translations/it.ts`:

```python
from install_os_in_usb.core.i18n import translate

raise BackendError(translate("LinuxOfflineBackend", "No space left on {device}.").format(device=disk))
```

- Il primo argomento è la classe o il modulo a cui appartiene il messaggio; il testo
  è scritto per esteso nella chiamata (niente f-string) e i segnaposto hanno un nome
  e si riempiono con `.format()` dopo la chiamata.
- Poi, da `src/install_os_in_usb/`, aggiungilo al catalogo e scrivi l'italiano tra
  `<translation>` e `</translation>` (con Qt Linguist o con qualsiasi editor):

  ```bash
  pyside6-lupdate -locations none -no-obsolete -source-language en -target-language it $(git ls-files '*.py') -ts resources/translations/it.ts
  ```

- `pytest -q` ti dice se un messaggio non ha la traduzione italiana, se un segnaposto
  è diverso o se `it.ts` conserva un messaggio che il codice non ha più.
- Per vedere il testo inglese: `INSTALL_OS_IN_USB_LANGUAGE=en install-os-in-usb`.

I messaggi più vecchi sono ancora scritti in italiano; spostare un file è un
contributo gradito e autonomo. Le traduzioni in altre lingue saranno benvenute
quando tutti i messaggi saranno passati.

## Come vengono gestite le pull request

Vogliamo che contribuire qui valga il tuo tempo.

- **Una prima risposta entro due giorni.** Ogni pull request e ogni issue riceve una
  risposta — una revisione, una domanda o almeno una conferma di lettura — entro due giorni.
- **CI per chi contribuisce la prima volta.** GitHub trattiene i controlli automatici
  della prima pull request finché un maintainer non li approva; lo facciamo durante la
  prima revisione.
- **Le revisioni distinguono ciò che blocca da ciò che no.** Una revisione separa le
  modifiche necessarie prima dell'unione dai suggerimenti che possono aspettare. I punti
  non bloccanti diventano issue a parte, così non trattengono la tua pull request.
- **Unione.** Una pull request viene unita quando la CI è verde, `ruff check` e `pytest`
  passano e i punti bloccanti sono risolti. Di solito usiamo lo squash con un messaggio di
  commit pulito e ti manteniamo come autore o coautore.
- **Riconoscimento.** Ogni contributo unito — codice, documentazione, traduzioni,
  segnalazioni da hardware — compare nella sezione [Chi ha contribuito](README.it.md#chi-ha-contribuito)
  del README e nelle note di rilascio in [CHANGELOG.md](CHANGELOG.md).
- **Lavori fermi.** Se una pull request resta senza attività per 30 giorni dopo una
  revisione, possiamo completarla noi; i tuoi commit e il riconoscimento restano.
- **Trasparenza.** Alcune revisioni e la manutenzione ordinaria sono svolte con l'aiuto
  di un assistente di intelligenza artificiale (Claude Code). I suoi commenti sono
  segnalati come tali e seguono le regole di questa pagina. Puoi sempre chiedere un
  maintainer umano.

## Segnalare errori e chiedere funzionalità

Usa i modelli delle issue: chiedono le informazioni che finiamo sempre per dover chiedere
(sistema operativo, ISO, disco, modalità di avvio, cosa mostrava la finestra di log). Una
issue senza queste informazioni richiede diversi giri di domande prima che qualcuno possa aiutare.

Per questioni di sicurezza non aprire una issue pubblica: contatta privatamente i
manutentori (nel Codice di condotta trovi come raggiungerci).

## Licenza dei contributi

Questo progetto è rilasciato sotto **GNU General Public License v3.0**. Inviando una pull
request accetti che il tuo contributo sia rilasciato con la stessa licenza e dichiari di
avere il diritto di proporlo.

Non aggiungere dipendenze con licenze incompatibili con la GPLv3 e non includere codice
copiato da progetti con licenze incompatibili.
