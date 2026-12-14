# Architettura

🇬🇧 [English version](architecture.md)

## Flusso principale (modalità macchina virtuale)

1. L'utente sceglie una ISO e un disco USB nell'interfaccia.
2. Il programma chiede i privilegi (polkit su Linux, UAC su Windows).
3. Il disco viene smontato / messo offline.
4. QEMU viene avviato con il disco come `format=raw` e la ISO come CD-ROM, con firmware UEFI (OVMF).
5. L'utente completa l'installazione nativa dentro la finestra di QEMU.
6. Alla chiusura della macchina virtuale il disco è avviabile su hardware reale.

## Moduli

| Modulo | Responsabilità |
|---|---|
| `__main__.py` | Punto di ingresso. Importa Qt in ritardo, così l'avvio resta rapido. |
| `gui/app.py` | L'unica finestra: modulo, registro, barra di avanzamento, conferme. |
| `gui/worker.py` | `QThread` che esegue un backend e riporta i risultati con i segnali. |
| `core/disks.py` | Rilevazione dei dischi rimovibili (`lsblk` su Linux, `Get-Disk` su Windows). |
| `core/privileges.py` | Elevazione dei privilegi: `pkexec`/`sudo` su Linux, UAC su Windows. |
| `core/unmount.py` | Libera il disco di destinazione prima della scrittura. |
| `backends/base.py` | Tipi comuni a tutti i backend: richiesta, impostazioni, errori. |
| `backends/registry.py` | Quale motore serve quale modalità, e i requisiti di quella modalità. L'interfaccia chiede qui invece di importare i backend uno per uno. |
| `backends/vm.py` | Il motore QEMU (v0.1). |
| `backends/linux_offline.py` | Motore offline Debian/Ubuntu (v0.2): GPT, unsquashfs, chroot, GRUB UEFI rimovibile. |
| `backends/windows_offline.py` | Previsto per la v0.3. Il registro elenca già la modalità, senza motore, così l'interfaccia può dirlo con garbo. |

I backend non toccano mai Qt e l'interfaccia non lancia mai un sottoprocesso:
tutto passa attraverso `InstallRequest` e la funzione di avanzamento, così in
futuro anche un'interfaccia a riga di comando potrà riusare gli stessi motori.

## Scelte su QEMU

Sono scelte deliberate: non vanno «ottimizzate» senza una prova su hardware reale.

| Scelta | Motivo |
|---|---|
| Firmware UEFI (OVMF) | Il disco deve avviarsi sui computer moderni. Una copia scrivibile di `OVMF_VARS` per ogni esecuzione conserva le voci di avvio create dall'installatore senza toccare il file di sistema condiviso. L'immagine del codice e quella delle variabili si prendono sempre come **coppia abbinata**, da `FIRMWARE_PAIRS` o da `SECURE_BOOT_FIRMWARE_PAIRS`: unire un'immagine da 4 MiB a variabili da 2 MiB produce una macchina che non si avvia, e il sintomo non somiglia per niente alla causa. |
| AHCI/SATA (`ide-hd`), non virtio | L'installatore di Windows non contiene i driver virtio, quindi un disco virtio per lui semplicemente non esiste. SATA è più lento ma funziona con qualsiasi ISO. |
| `-boot once=d` | L'installazione di Windows si riavvia a metà. Avviare la ISO solo la prima volta permette al secondo avvio di proseguire dal disco invece di ricominciare da capo. |
| `cache=none` | Nulla resta nella cache del sistema ospite, dove uno spegnimento improvviso lo perderebbe. |
| `-cpu max` | Espone il modello di CPU più ricco che l'acceleratore può offrire, comprese le istruzioni richieste da Windows 11. |
| Rete in modalità utente | Permette all'installatore di scaricare aggiornamenti e pacchetti lingua senza privilegi aggiuntivi per un bridge. |
| TPM 2.0 opzionale | Windows 11 richiede TPM 2.0 e Secure Boot. Se `swtpm` è installato il backend avvia un TPM emulato nella directory temporanea della singola esecuzione e passa il suo socket a QEMU tramite `-tpmdev emulator` e `-device tpm-tis`. Senza `swtpm` il comando resta invariato e vale ancora la modifica al registro. |
| Secure Boot opzionale | L'altra metà del controllo di Windows 11. Quando l'utente lo chiede, la coppia di firmware viene presa da `SECURE_BOOT_FIRMWARE_PAIRS` e la macchina riceve `smm=on`, `-global driver=cfi.pflash01,property=secure,value=on` e `-global ICH9-LPC.disable_s3=1`: il firmware tiene l'archivio delle chiavi in SMRAM, quindi è a prova di manomissione solo finché l'immagine del codice resta in sola lettura, ed edk2 chiede di disattivare S3 con una build SMM. Chiedere Secure Boot senza avere il firmware installato è un **errore, non un ripiego**: il firmware normale si avvierebbe, girerebbe per mezz'ora e poi fallirebbe proprio il controllo che l'utente voleva superare. Con Secure Boot disattivato la riga di comando resta identica a prima. |

## Gestione dei privilegi

Viene elevato solo il comando che tocca il disco, non tutto il programma.
Su Linux si preferisce `pkexec` perché mostra una richiesta grafica, ma azzera
l'ambiente — lasciando QEMU senza schermo — quindi `DISPLAY`, `XAUTHORITY`,
`WAYLAND_DISPLAY` e `XDG_RUNTIME_DIR` vengono reinseriti tramite `env` dall'altra
parte. L'alternativa è `sudo -E`.

Su Windows il comando viene avvolto in un `Start-Process -Verb RunAs -Wait` di
PowerShell, che fa comparire la richiesta UAC. Il `-Wait` non è facoltativo: chi
chiama considera il comando restituito come l'installazione stessa, quindi deve
restare in attesa finché il processo reale non termina.

## Restituzione del disco

Il rilascio del disco viene annullato dove la piattaforma lo richiede. Su Windows
il disco era stato messo offline, e un disco lasciato offline resta invisibile in
Esplora file — cosa che somiglia in tutto a un disco distrutto dal programma:
`restore_disk()` lo rimette online in un blocco `finally`, sia che l'installazione
sia riuscita, fallita o stata annullata. Su Linux non c'è nulla da annullare: le
partizioni smontate sono lo stato previsto. `restore_disk()` segnala gli errori
invece di sollevarli, perché un problema nel riordino non deve mai nascondere
l'esito dell'installazione.

## Modalità offline (tappe successive)

- **Debian/Ubuntu**: partizionamento GPT (ESP + root), `unsquashfs` del filesystem live,
  chroot per utente/lingua/fuso orario, `grub-install --target=x86_64-efi --removable`.
- **Windows**: partizionamento GPT (ESP + NTFS), `wimapply install.wim`,
  copia dei file di avvio EFI dalla ISO e creazione del BCD, `unattend.xml` per utente e impostazioni.

## Test

I test non devono mai richiedere un disco reale, i privilegi di root o la rete.
I comandi esterni vengono sostituiti da finti equivalenti e i test dell'interfaccia
girano sulla piattaforma `offscreen` di Qt. Quello che non si può verificare così
è se un disco preparato dalla modalità VM si avvii davvero su hardware reale:
per questo esiste il modello «report hardware» nelle issue.
