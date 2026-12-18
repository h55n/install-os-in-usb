# Install OS in USB

[![CI](https://github.com/hackinglabs-stack/install-os-in-usb/actions/workflows/ci.yml/badge.svg)](https://github.com/hackinglabs-stack/install-os-in-usb/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/hackinglabs-stack/install-os-in-usb?include_prereleases)](https://github.com/hackinglabs-stack/install-os-in-usb/releases)
[![License: GPL v3](https://img.shields.io/badge/license-GPLv3-blue.svg)](LICENSE)
[![Good first issues](https://img.shields.io/github/issues/hackinglabs-stack/install-os-in-usb/good%20first%20issue?color=7057ff&label=good%20first%20issues)](https://github.com/hackinglabs-stack/install-os-in-usb/labels/good%20first%20issue)
[![PRs welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](CONTRIBUTING.it.md)

🇬🇧 [English version](README.md)

Installa un sistema operativo completo (Windows o Linux) su un disco esterno USB
partendo da un file ISO, da Windows 11 o da Ubuntu/Debian, con interfaccia grafica.

> ## ⚠ BETA — v0.4.3, software in sviluppo e in prova
>
> **Il programma cancella il disco che gli indichi.** Usalo solo con dischi e dati
> che puoi permetterti di perdere, e tieni una copia di sicurezza.
>
> Il 15/12/2026 la modalità macchina virtuale ha portato a termine la sua **prima
> installazione su hardware reale** (Ubuntu 24.04), e quel disco si è poi **avviato
> su un altro PC**, un notebook Lenovo — senza rete, però, perché il sistema era stato
> configurato dentro una macchina virtuale ([#55](https://github.com/hackinglabs-stack/install-os-in-usb/issues/55)). Le modalità
> offline non sono mai state provate fuori di qui. Ogni esecuzione è una prova: se qualcosa va storto,
> [raccontacelo](https://github.com/hackinglabs-stack/install-os-in-usb/issues/1) — questa fase serve esattamente a quello.
>
> Che cosa funziona oggi: la **modalità macchina virtuale** (qualsiasi ISO, con TPM
> 2.0 emulato e Secure Boot facoltativi per Windows 11), la **modalità offline
> Debian/Ubuntu** da Linux e la **modalità offline Windows** da Windows, entrambe
> senza macchina virtuale.

## 🙌 Cerchiamo tester e collaboratori!

Aiutaci a migliorare Install OS in USB. Cerchiamo utenti Windows e Linux disponibili
a testare il software, segnalare bug, suggerire miglioramenti e contribuire allo
sviluppo del progetto open source.

Provare il programma su hardware vero è la cosa più utile in assoluto in questo
momento, e non richiede di scrivere codice: una [segnalazione hardware](https://github.com/hackinglabs-stack/install-os-in-usb/issues/new?template=hardware_report.yml) che racconti se
il disco è partito sul tuo computer vale quanto una patch. Se invece vuoi scrivere
codice, si comincia dalla [guida per contribuire](https://github.com/hackinglabs-stack/install-os-in-usb/blob/main/CONTRIBUTING.it.md) e dall'etichetta
[`good first issue`](https://github.com/hackinglabs-stack/install-os-in-usb/labels/good%20first%20issue).

## Download

Ogni release contiene pacchetti pronti, quindi non servono né Python né pip.

### [⬇ Scarica la versione 0.4.3](https://github.com/hackinglabs-stack/install-os-in-usb/releases/tag/v0.4.3)

Fai clic sul file per il tuo sistema per scaricarlo; il link qui sopra porta alla
pagina della release, con le note. Finora tutte le release sono beta pubblicate come
pre-release, che il link «ultima release» di GitHub salta, quindi qui i file sono
collegati direttamente. `<ver>` nei comandi qui sotto è la versione della release,
qui `0.4.3`:

| Pacchetto | Per | File |
|---|---|---|
| Installer per Windows | Windows 10/11, 64 bit | [`install-os-in-usb-0.4.3-setup.exe`](https://github.com/hackinglabs-stack/install-os-in-usb/releases/download/v0.4.3/install-os-in-usb-0.4.3-setup.exe) |
| Windows portabile | Windows 10/11, 64 bit, senza installazione | [`install-os-in-usb-0.4.3-windows-x64.zip`](https://github.com/hackinglabs-stack/install-os-in-usb/releases/download/v0.4.3/install-os-in-usb-0.4.3-windows-x64.zip) |
| AppImage | Linux a 64 bit (x86_64) con glibc 2.34+: Ubuntu 22.04, Debian 12, Fedora 35 o più recenti | [`install-os-in-usb-0.4.3-x86_64.AppImage`](https://github.com/hackinglabs-stack/install-os-in-usb/releases/download/v0.4.3/install-os-in-usb-0.4.3-x86_64.AppImage) |
| Pacchetto Debian | Debian 12, Ubuntu 24.04 LTS o più recenti, 64 bit (PySide6 incluso) | [`install-os-in-usb_0.4.3_amd64.deb`](https://github.com/hackinglabs-stack/install-os-in-usb/releases/download/v0.4.3/install-os-in-usb_0.4.3_amd64.deb) |
| Pacchetto Fedora | Fedora (versioni correnti) | [`install-os-in-usb-0.4.3-1.noarch.rpm`](https://github.com/hackinglabs-stack/install-os-in-usb/releases/download/v0.4.3/install-os-in-usb-0.4.3-1.noarch.rpm) |
| Pacchetto Arch Linux | Arch Linux e derivate | [`install-os-in-usb-0.4.3-1-any.pkg.tar.zst`](https://github.com/hackinglabs-stack/install-os-in-usb/releases/download/v0.4.3/install-os-in-usb-0.4.3-1-any.pkg.tar.zst) |

I pacchetti contengono il programma, non gli strumenti di sistema che usa: QEMU, il
firmware UEFI e gli strumenti di partizionamento vengono dal tuo sistema, come
elencato nei [Requisiti](#requisiti).

**Windows** (`-setup.exe` o `-windows-x64.zip`)

- L'installer aggiunge una voce al menu Start; lo zip è lo stesso programma, da
  estrarre dove vuoi. In entrambi i casi si avvia sempre come amministratore, quindi
  Windows chiede la conferma (UAC) ogni volta: scrivere un disco intero richiede
  questi privilegi.
- Estrai lo zip solo in una cartella in cui gli altri utenti del PC non possono
  scrivere (il tuo profilo, non una cartella condivisa): il programma si avvia sempre
  come amministratore, quindi chi può sostituire un file nella sua cartella può
  eseguire codice come amministratore. L'installer lo mette in Programmi, che è
  protetta.
- Chiudi il programma prima di installare una versione più recente o di
  disinstallarlo: l'installer te lo chiede e aspetta.
- La modalità macchina virtuale richiede [QEMU per Windows](https://www.qemu.org/download/#windows),
  che non è incluso; l'installer rimanda alla pagina da cui scaricarlo. Installalo
  nella cartella predefinita (`C:\Program Files\qemu`) oppure aggiungilo al `PATH`.
  La modalità offline Windows non richiede altro: `diskpart`, DISM e `bcdboot` sono
  già in Windows.
- L'eseguibile non ha ancora una firma digitale, quindi al primo avvio può comparire
  «Windows ha protetto il PC» (SmartScreen): fai clic su **Ulteriori informazioni**,
  poi su **Esegui comunque**.

**AppImage** (`-x86_64.AppImage`)

```bash
chmod +x install-os-in-usb-<ver>-x86_64.AppImage
./install-os-in-usb-<ver>-x86_64.AppImage
```

- L'AppImage si monta da sola tramite FUSE. Se si ferma con un errore di FUSE,
  avviala con `--appimage-extract-and-run` oppure installa FUSE come spiega la
  [documentazione di AppImage](https://docs.appimage.org/user-guide/troubleshooting/fuse.html).
- Installa gli strumenti di sistema dalla tua distribuzione. Su Debian/Ubuntu, per
  la modalità macchina virtuale `sudo apt install qemu-system-x86 ovmf` (più
  `swtpm` per Windows 11); per la modalità offline Debian/Ubuntu
  `sudo apt install parted dosfstools e2fsprogs squashfs-tools util-linux udev`.
- In una sessione X11 la finestra richiede anche `libxcb-cursor0`, che una
  Ubuntu 22.04 appena installata non ha: `sudo apt install libxcb-cursor0`.
- La modalità offline Debian/Ubuntu richiede i privilegi di root:
  `sudo -E ./install-os-in-usb-<ver>-x86_64.AppImage`. Se lo avvii senza, il
  programma ti mostra quel comando con il percorso reale del file.
- `sudo -E` esegue il file come root. Tienilo in una cartella in cui puoi scrivere
  solo tu e avvialo così solo se l'hai scaricato dalla pagina delle release: tutto
  ciò che contiene viene eseguito con i privilegi di root.

**Pacchetto Debian** (`_amd64.deb`, Debian 12, Ubuntu 24.04 LTS o più recenti)

```bash
sudo apt install ./install-os-in-usb_<ver>_amd64.deb
```

- Il `./` è importante: dice ad apt di installare il file invece di cercare il nome
  nell'archivio. apt scarica e installa insieme tutte le dipendenze: QEMU, il
  firmware UEFI, gli strumenti di partizionamento e le librerie di sistema.
- PySide6 (Qt) è dentro il pacchetto, in `/usr/lib/install-os-in-usb`, quindi non
  importa se la tua versione di Debian o Ubuntu ha i pacchetti di PySide6.
- Se lo installi con `dpkg -i`, invece, non viene scaricato niente: completa con
  `sudo apt -f install`.
- Il programma compare nel menu delle applicazioni come **Install OS in USB** e come
  comando `install-os-in-usb`. La modalità offline Debian/Ubuntu richiede i
  privilegi di root: `sudo -E install-os-in-usb`.

**Pacchetto Fedora** (`.noarch.rpm`)

```bash
sudo dnf install ./install-os-in-usb-<ver>-1.noarch.rpm
```

dnf scarica tutte le dipendenze dai repository di Fedora, compresi PySide6
(`python3-pyside6`) e QEMU.

**Pacchetto Arch Linux** (`.pkg.tar.zst`)

```bash
sudo pacman -U ./install-os-in-usb-<ver>-1-any.pkg.tar.zst
```

pacman scarica tutte le dipendenze dai repository di Arch, compresi PySide6
(`pyside6`) e QEMU. I pacchetti non sono firmati, quindi pacman può chiederti una
conferma.

**Per le segnalazioni di bug**, `install-os-in-usb --version` mostra la versione e
`install-os-in-usb --self-test` controlla che la build funzioni: carica tutti i
moduli, controlla i requisiti di ogni modalità e costruisce la finestra senza
mostrarla, finendo con `OK`. Con l'AppImage, lancia il file stesso con queste
opzioni. L'eseguibile per Windows non ha una finestra di console, quindi stampa
soltanto se l'uscita va in un file: da un terminale aperto come amministratore
esegui
`& "C:\Program Files\Install OS in USB\install-os-in-usb.exe" --self-test > self-test.txt`
e apri `self-test.txt`. Su qualsiasi sistema il pulsante **Salva registro…** salva il registro con
in cima la versione, il sistema e i requisiti della modalità scelta.

L'installazione con pip descritta in [Installazione (sviluppo)](#installazione-sviluppo)
resta, per chi sviluppa e per i sistemi senza un pacchetto.

## Obiettivo

1. Apri il programma.
2. Scegli il file ISO (Windows 10/11, Ubuntu, Debian, altre distribuzioni).
3. Scegli il disco USB di destinazione.
4. Segui l'installazione in una finestra: scelta lingua, utente, password, ecc.
5. Al termine, il disco USB è avviabile su qualsiasi PC (UEFI).

## Anteprima

> Immagini dimostrative generate dall'interfaccia con dati simulati.

| Avvio: scelta ISO e disco | Installazione in corso (modalità VM) |
|---|---|
| ![Avvio](docs/img/anteprima-1-avvio.png) | ![Installazione](docs/img/anteprima-2-installazione.png) |

| Installazione completata | Modalità offline Debian/Ubuntu: l'account da creare |
|---|---|
| ![Completata](docs/img/anteprima-3-completata.png) | ![Modalità offline](docs/img/anteprima-4-offline.png) |

## Come funziona

Tre modalità: una comune a tutti i sistemi e due offline che scrivono il disco
direttamente:

| Modalità | Sistemi supportati | Come |
|---|---|---|
| **VM** (motore generico) | Qualsiasi ISO | Avvia l'installer nativo dentro QEMU, con il disco USB passato come disco fisico. L'installazione avviene nella finestra del programma. |
| **Offline Debian/Ubuntu** (veloce) | ISO live Debian/Ubuntu, da Linux | Estrae il sistema dalla ISO direttamente sul disco, configura utente, lingua e bootloader senza macchina virtuale. Scegli la modalità, compila i dati dell'account e il disco viene scritto direttamente. |
| **Offline Windows** (veloce) | ISO di Windows 10/11, da Windows | Applica un'edizione dell'immagine con DISM, scrive i file di avvio con `bcdboot` e un file di risposte con il tuo account, così il primo avvio porta dritto al desktop. Non c'è l'installazione di Windows, quindi niente trucchi per TPM o Secure Boot. |

## Requisiti

- **Host Linux** (Ubuntu 22.04+/Debian 12+): `qemu-system-x86`, `ovmf`, `squashfs-tools`, `parted`, `polkit`, `udisks2`. Opzionale: `swtpm` per Windows 11. Python 3.11+ solo se lo avvii dai sorgenti.
- **Host Windows 11**: avviato come amministratore. La modalità macchina virtuale richiede QEMU per Windows; la modalità offline Windows usa solo strumenti già presenti in Windows (`diskpart`, `DISM`, `bcdboot`). Python 3.11+ solo se lo avvii dai sorgenti.

## Installazione

```bash
pip install install-os-in-usb
install-os-in-usb                # oppure: python -m install_os_in_usb
```

[![PyPI](https://img.shields.io/pypi/v/install-os-in-usb)](https://pypi.org/project/install-os-in-usb/)

Questo installa il programma, **non** gli strumenti di sistema che il programma
usa. QEMU, i firmware UEFI e il resto dell'elenco qui sopra vanno comunque
installati a parte; il pulsante **Controlla requisiti** dice che cosa manca.
I pacchetti completi — AppImage, `.deb` e installer per Windows — arrivano con
la v0.4.

## Installazione da sorgente (per sviluppare)

```bash
git clone https://github.com/hackinglabs-stack/install-os-in-usb.git
cd install-os-in-usb
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
install-os-in-usb                # oppure: python -m install_os_in_usb
```

## Struttura del progetto

```
src/install_os_in_usb/
├── __main__.py        # punto di ingresso
├── gui/               # interfaccia PySide6 (Qt)
├── core/              # rilevazione e controlli dei dischi, privilegi, controllo ESP, registro
└── backends/          # motori di installazione: vm (QEMU), linux_offline, windows_offline
docs/                  # documentazione tecnica e roadmap
tests/                 # test automatici
```

## Roadmap

- [x] **v0.1** – GUI, rilevazione dischi USB, scelta ISO, installazione via QEMU (qualsiasi SO), TPM 2.0 e Secure Boot facoltativi — [rifiniture in corso](https://github.com/hackinglabs-stack/install-os-in-usb/milestone/5)
- [x] **v0.2** – Modalità offline Debian/Ubuntu con creazione utente, raggiungibile dall'interfaccia
- [x] **[v0.3](https://github.com/hackinglabs-stack/install-os-in-usb/milestone/2)** – Modalità offline Windows 10/11 da Windows (DISM + bcdboot + unattend.xml), installazioni portabili e controllo dell'avvio in modalità VM, controlli di sicurezza sui dischi
- [x] **[v0.4](https://github.com/hackinglabs-stack/install-os-in-usb/milestone/3)** – Pacchetti: AppImage e `.deb` per Linux, installer e zip portabile per Windows
- [ ] **[v0.5](https://github.com/hackinglabs-stack/install-os-in-usb/milestone/4)** – Internazionalizzazione dell'interfaccia (italiano e inglese) e revisione grafica · *iniziata: il meccanismo delle traduzioni c'è, e i messaggi passano all'inglese un file alla volta*
- [ ] **v1.0** – Prima versione stabile

## Uso della modalità macchina virtuale

1. Installa i requisiti elencati qui sopra.
2. Avvia il programma e premi **Controlla requisiti** per verificare che QEMU e il
   firmware UEFI siano stati trovati.
3. Scegli la ISO e il disco di destinazione, premi **Avvia installazione** e scrivi
   la parola di conferma: tutto ciò che si trova su quel disco sta per essere perso.
4. L'installatore del sistema scelto si apre in una finestra di QEMU. Completalo
   come faresti su un PC normale.
5. Chiudi la macchina virtuale a installazione finita. Il disco ora si avvia su
   altri computer (UEFI).

**Il sistema installato è preparato per l'hardware della macchina virtuale**, perché
l'installatore vede soltanto quella: una scheda di rete virtio e un disco SATA. Sul
PC vero alcuni dispositivi, soprattutto la rete, potrebbero aver bisogno di driver o
firmware da installare dopo ([#55](https://github.com/hackinglabs-stack/install-os-in-usb/issues/55)). Per Debian e Ubuntu, la modalità offline
è quella pensata per un disco che passa da un PC all'altro.

**Con le ISO di Windows 11** servono un TPM 2.0 **e Secure Boot**. Se `swtpm` è
installato (Debian/Ubuntu: `sudo apt install swtpm`) la macchina virtuale fornisce
automaticamente un TPM emulato. Per Secure Boot metti la spunta a **Secure Boot**
nelle opzioni avanzate: la macchina virtuale userà un firmware UEFI con Secure Boot
(Debian/Ubuntu: `sudo apt install ovmf`). Con entrambi, Windows 11 si installa senza
la modifica al registro con `Maiusc+F10`; senza, la modifica resta valida.

**Le ISO di Windows ricevono anche un piccolo file di risposte**, su una minuscola
chiavetta USB virtuale che l'installatore legge da solo. Non risponde a nessuna
domanda dell'installazione: rende solo il risultato portabile. Niente cifratura
BitLocker automatica (che legherebbe il disco al TPM *emulato* e chiederebbe la
chiave di ripristino al primo PC vero), niente ibernazione, e i dischi interni dei
PC su cui si avvia restano offline.

**Alla chiusura della macchina virtuale** il programma controlla che sulla
partizione EFI del disco ci sia `EFI\BOOT\BOOTX64.EFI`, il file che ogni PC avvia
da un disco che non ha mai visto. Le voci di avvio create dall'installatore stavano
nel firmware della macchina virtuale e sono sparite: se il file manca, il programma
ci copia il bootloader installato e lo scrive nel registro.

## Usare la modalità offline Debian/Ubuntu

Più veloce della modalità macchina virtuale, perché non emula niente: il sistema
live contenuto nella ISO viene scritto direttamente sul disco. **Funziona solo da
Linux** e richiede i privilegi di root: se lo avvii senza, il programma ti dice il
comando esatto per la build che usi (`sudo -E` seguito dal percorso dell'AppImage,
oppure `sudo -E install-os-in-usb`).

1. Installa gli strumenti: `sudo apt install parted dosfstools e2fsprogs squashfs-tools util-linux udev`
2. Avvia il programma e scegli **Offline Debian/Ubuntu (senza macchina virtuale)**
   nella casella della modalità. Al posto delle opzioni della macchina virtuale
   compaiono i dati dell'account.
3. Compila nome, nome utente, password, nome del computer, lingua e fuso orario.
   Sono quelli che avrà il sistema installato: nessuno li chiederà più dopo, perché
   non c'è nessun installer che li chieda. La password è obbligatoria: senza,
   l'account verrebbe creato bloccato e nessuno potrebbe accedere.
4. Scegli la ISO (un'immagine **live** di Debian o Ubuntu, quelle che contengono
   `casper/filesystem.squashfs` oppure `live/filesystem.squashfs`) e il disco, poi
   premi **Avvia installazione** e scrivi la parola di conferma.
5. Il disco viene partizionato (GPT: una ESP più una radice ext4), il sistema viene
   estratto, il livello live viene rimosso e viene installato un GRUB UEFI
   rimovibile, così il disco si avvia anche su computer che non ha mai visto.

Il pulsante **Controlla requisiti** mostra gli strumenti di questa modalità, non
quelli di QEMU: il controllo segue la modalità selezionata.

Il bootloader è GRUB nel percorso dei supporti rimovibili `EFI/BOOT/BOOTX64.EFI`,
dietro lo shim firmato quando l'immagine lo contiene (così il disco parte anche con
Secure Boot attivo), e nessuna voce di avvio viene scritta nel firmware di un PC.
L'initramfs è generico, con i driver USB che servono agli altri PC.

## Usare la modalità offline Windows

Più veloce della modalità macchina virtuale e senza domande durante l'installazione:
Windows viene applicato direttamente sul disco. **Funziona solo da Windows** (10 o
11) e il programma va avviato come amministratore, cosa che il pacchetto per Windows
fa sempre. Da Linux, installa Windows con la modalità macchina virtuale.

1. Avvia il programma come amministratore e scegli **Offline Windows** nella casella
   della modalità.
2. Compila i dati dell'account: nome, nome utente (al massimo 20 caratteri),
   password, nome del computer (al massimo 15 lettere, cifre o trattini), lingua e
   fuso orario. In **Edizione di Windows** puoi indicare l'edizione da installare
   (Pro, Home, Education…); se resta vuoto si usa Pro, quando la ISO ce l'ha.
3. Scegli una ISO di Windows scaricata da Microsoft (contiene `sources\install.wim`
   oppure `sources\install.esd`) e il disco, premi **Avvia installazione** e scrivi
   la parola di conferma. Serve un disco di almeno 32 GB; un SSD USB è molto più
   veloce, e alcune chiavette che si dichiarano «rimovibili» avviano Windows male.
4. Il disco viene partizionato (GPT: EFI, MSR, Windows), l'edizione viene applicata,
   poi vengono scritti il file di risposte, la SAN policy e i file di avvio.
5. Al primo avvio Windows prepara i dispositivi e crea il tuo account da solo: ci
   vogliono alcuni minuti e un riavvio o due, e restano solo le domande sulla
   privacy.

Come nella modalità macchina virtuale, il disco non riceve la cifratura BitLocker
automatica né l'ibernazione, e i dischi interni dei PC su cui si avvia restano offline.

## Avvertenze

- **Il programma cancella completamente il disco USB di destinazione.** Controlla sempre di aver selezionato il disco giusto.
- Che cosa fa il programma per tenerti lontano dal disco sbagliato: elenca solo i
  dischi USB, e mai quello da cui gira il computer stesso (su Linux un disco con `/`,
  `/boot`, lo swap o il supporto di una sessione live; su Windows i dischi di avvio e
  di sistema). Rifiuta il disco su cui si trova la ISO e un disco troppo piccolo per
  la ISO, prima di chiedere conferma. Subito prima di cancellare rilegge il disco e si
  ferma se nel frattempo sono cambiati numero di serie, dimensione o modello.
- Il file ISO di Windows deve essere ottenuto legalmente dal sito Microsoft; questo progetto non distribuisce alcun sistema operativo.
- L'esecuzione di Windows da disco USB (ex "Windows To Go") non è più supportata ufficialmente da Microsoft: può funzionare, ma senza garanzie.

## Contribuire

I contributi sono benvenuti, da una correzione di una riga a un intero backend.

- Leggi la **[guida per contribuire](CONTRIBUTING.it.md)**: preparazione dell'ambiente, come
  fare prove in sicurezza su un file di loopback invece che su un disco vero, come aprire una
  pull request.
- Buoni punti di partenza sono le issue con etichetta
  [`good first issue`](https://github.com/hackinglabs-stack/install-os-in-usb/labels/good%20first%20issue)
  e [`help wanted`](https://github.com/hackinglabs-stack/install-os-in-usb/labels/help%20wanted).
- **Le segnalazioni da hardware reale valgono quanto il codice**: usa il
  [modello di segnalazione hardware](https://github.com/hackinglabs-stack/install-os-in-usb/issues/new?template=hardware_report.yml)
  per dirci se un disco si è avviato sulla tua macchina. Il pulsante **Salva
  registro…** salva il registro con versione e requisiti in cima: allega quel file.

### Dove serve aiuto adesso

Le issue sono scritte in inglese, ma puoi commentare e chiedere in italiano.

| Conosci… | Da dove partire |
|---|---|
| Niente di particolare | [Registrare una GIF dimostrativa](https://github.com/hackinglabs-stack/install-os-in-usb/issues/13) · [Provare su hardware reale](https://github.com/hackinglabs-stack/install-os-in-usb/issues/1), in ogni modalità e soprattutto offline Windows |
| Qt / PySide6 | [Traduzioni con Qt Linguist](https://github.com/hackinglabs-stack/install-os-in-usb/issues/18): il meccanismo c'è; primi passi: [l'aiuto della riga di comando](https://github.com/hackinglabs-stack/install-os-in-usb/issues/63) · [le finestre di dialogo](https://github.com/hackinglabs-stack/install-os-in-usb/issues/64) · [l'intestazione del registro salvato](https://github.com/hackinglabs-stack/install-os-in-usb/issues/67) · [l'autoverifica](https://github.com/hackinglabs-stack/install-os-in-usb/issues/68) |
| Windows | La modalità offline Windows da Linux: applicare l'immagine con wimlib è facile, scrivere il BCD senza `bcdboot` è la questione aperta |
| Debian / Ubuntu | [La modalità VM adatta il sistema alla macchina virtuale](https://github.com/hackinglabs-stack/install-os-in-usb/issues/55): perché la rete non funzionava su un PC vero, e che cosa farne |

Ogni pull request riceve una prima risposta entro due giorni e ogni contributo unito
viene riconosciuto: vedi [Come vengono gestite le pull request](CONTRIBUTING.it.md#come-vengono-gestite-le-pull-request).

Chi partecipa è tenuto a rispettare il nostro [Codice di condotta](CODE_OF_CONDUCT.it.md).

## Chi ha contribuito

Grazie a tutte le persone che aiutano a costruire questo progetto. Codice,
documentazione, traduzioni e segnalazioni da hardware reale contano allo stesso modo.

| Persona | Contributi |
|---|---|
| [@flaviomartil](https://github.com/flaviomartil) | TPM 2.0 emulato per Windows 11 ([#6](https://github.com/hackinglabs-stack/install-os-in-usb/pull/6)) · **tutto il backend offline Debian/Ubuntu** ([#7](https://github.com/hackinglabs-stack/install-os-in-usb/pull/7)), il motore della v0.2 |
| [@Pietro00x](https://github.com/Pietro00x) | **Tutto il backend offline Windows** ([#22](https://github.com/hackinglabs-stack/install-os-in-usb/pull/22)), il motore della v0.3 · installazioni portabili e controlli di sicurezza sui dischi in modalità VM ([#22](https://github.com/hackinglabs-stack/install-os-in-usb/pull/22)) · **tutti i pacchetti della v0.4**: AppImage ([#23](https://github.com/hackinglabs-stack/install-os-in-usb/pull/23)), installer e zip portabile per Windows ([#25](https://github.com/hackinglabs-stack/install-os-in-usb/pull/25)), pacchetto Debian ([#26](https://github.com/hackinglabs-stack/install-os-in-usb/pull/26)) · messaggi che nominano il pacchetto che stai usando ([#24](https://github.com/hackinglabs-stack/install-os-in-usb/pull/24)) · niente finestre di console su Windows ([#27](https://github.com/hackinglabs-stack/install-os-in-usb/pull/27)) · **diciassette correzioni dalla revisione** — catena Secure Boot controllata per intero, file di avvio scritti in modo sicuro, pulizie che non si interrompono a metà, 598 fusi orari, il controllo sull'architettura x64 ([#45](https://github.com/hackinglabs-stack/install-os-in-usb/pull/45)) · **le licenze di tutti i componenti inclusi nei pacchetti**, un solo workflow di rilascio e strumenti di build fissati ([#54](https://github.com/hackinglabs-stack/install-os-in-usb/pull/54)) · perché un disco installato in modalità VM può restare senza rete su un altro PC, nei documenti di architettura ([#61](https://github.com/hackinglabs-stack/install-os-in-usb/pull/61)) e nei due README ([#66](https://github.com/hackinglabs-stack/install-os-in-usb/pull/66)) · il pacchetto PyPI costruito con il setuptools fissato ([#62](https://github.com/hackinglabs-stack/install-os-in-usb/pull/62)) · il modulo che seleziona la lingua anche quando questo computer la scrive in un altro modo ([#65](https://github.com/hackinglabs-stack/install-os-in-usb/pull/65)) |
| [@Singh-Gurparas](https://github.com/Singh-Gurparas) | `core/proc.py` nelle tabelle dell'architettura, e la riga vuota che spezzava in due ciascuna delle due ([#53](https://github.com/hackinglabs-stack/install-os-in-usb/pull/53)) — il primo contributo arrivato qui tramite una `good first issue` |

Progetto curato da [Hacking Labs APS](https://github.com/hackinglabs-stack).

## Licenza

Questo progetto è distribuito con licenza **GNU General Public License v3.0**.
Vedi il file [LICENSE](LICENSE).

Copyright © 2026 Hacking Labs APS
