# Install OS in USB

🇬🇧 [English version](README.md)

Installa un sistema operativo completo (Windows o Linux) su un disco esterno USB
partendo da un file ISO, da Windows 11 o da Ubuntu/Debian, con interfaccia grafica.

> **Stato:** pre-alpha. La modalità macchina virtuale (v0.1) è implementata e va
> provata su hardware reale; le modalità offline non sono ancora scritte. Considera
> ogni esecuzione come sperimentale e non usarla su un disco con dati importanti.

## Obiettivo

1. Apri il programma.
2. Scegli il file ISO (Windows 10/11, Ubuntu, Debian, altre distribuzioni).
3. Scegli il disco USB di destinazione.
4. Segui l'installazione in una finestra: scelta lingua, utente, password, ecc.
5. Al termine, il disco USB è avviabile su qualsiasi PC (UEFI).

## Anteprima

> Immagini dimostrative generate dall'interfaccia con dati simulati.

| Avvio: scelta ISO e disco | Installazione in corso (modalità VM) | Installazione completata (modalità offline) |
|---|---|---|
| ![Avvio](docs/img/anteprima-1-avvio.png) | ![Installazione](docs/img/anteprima-2-installazione.png) | ![Completata](docs/img/anteprima-3-completata.png) |

## Come funziona

Due modalità, una comune a tutti i sistemi e una ottimizzata per distribuzione:

| Modalità | Sistemi supportati | Come |
|---|---|---|
| **VM** (motore generico) | Qualsiasi ISO | Avvia l'installer nativo dentro QEMU, con il disco USB passato come disco fisico. L'installazione avviene nella finestra del programma. |
| **Offline** (veloce) | Debian/Ubuntu, poi Windows | Estrae il sistema dalla ISO direttamente sul disco, configura utente, lingua e bootloader senza macchina virtuale. |

## Requisiti

- **Host Linux** (Ubuntu 22.04+/Debian 12+): Python 3.11+, `qemu-system-x86`, `ovmf`, `wimtools`, `squashfs-tools`, `parted`, `polkit`. Opzionale: `swtpm` per Windows 11.
- **Host Windows 11**: Python 3.11+, QEMU per Windows, wimlib (binari). Richiede privilegi di amministratore.

## Installazione (sviluppo)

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
├── core/              # rilevazione dischi, gestione ISO, privilegi, log
└── backends/          # motori di installazione: vm (QEMU), linux_offline, windows_offline
docs/                  # documentazione tecnica e roadmap
tests/                 # test automatici
```

## Roadmap

- [x] **v0.1** – GUI, rilevazione dischi USB, scelta ISO, installazione via QEMU (qualsiasi SO)
- [ ] **v0.2** – Modalità offline Debian/Ubuntu con creazione utente
- [ ] **v0.3** – Modalità offline Windows 11 (wimlib + file di avvio + unattend.xml)
- [ ] **v0.4** – Pacchetti: AppImage/.deb per Linux, installer per Windows
- [ ] **v0.5** – Internazionalizzazione dell'interfaccia (italiano e inglese) e revisione grafica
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

**Con le ISO di Windows 11** serve un TPM 2.0. Se `swtpm` è installato
(Debian/Ubuntu: `sudo apt install swtpm`) la macchina virtuale ne fornisce uno
emulato automaticamente; altrimenti resta la consueta modifica al registro con
`Maiusc+F10`.

## Avvertenze

- **Il programma cancella completamente il disco USB di destinazione.** Controlla sempre di aver selezionato il disco giusto.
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
  per dirci se un disco si è avviato sulla tua macchina.

Chi partecipa è tenuto a rispettare il nostro [Codice di condotta](CODE_OF_CONDUCT.it.md).

## Licenza

Questo progetto è distribuito con licenza **GNU General Public License v3.0**.
Vedi il file [LICENSE](LICENSE).

Copyright © 2026 Hacking Labs APS
