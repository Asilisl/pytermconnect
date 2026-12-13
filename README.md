# PyTermConnect

PyTermConnect est un client terminal Windows moderne pour gérer plusieurs
connexions depuis une interface à onglets.

## Fonctionnalités

- Terminal PowerShell local via ConPTY
- Connexions SSH avec authentification par mot de passe ou clé
- Transfert de fichiers SFTP, FTP et FTPS
- Bureau distant RDP
- Accès bureau distant VNC
- Sessions enregistrées dans un coffre chiffré
- Exécution multiple sur plusieurs terminaux
- Émulation terminal, recherche, zoom et apparence personnalisable
- Mise à jour automatique depuis les releases GitHub

## Installation

Téléchargez le MSI de la dernière version, puis lancez-le avec Windows
Installer. Le programme est installé pour tous les utilisateurs dans
`C:\Program Files\PyTermConnect`.

Des raccourcis sont créés dans le menu Démarrer et sur le bureau.

## Utilisation

Au démarrage, PyTermConnect ouvre un terminal PowerShell local.

- **Session > Nouveau terminal local** : ouvre un autre PowerShell local.
- **Session > Connexion rapide** : crée une connexion SSH.
- **Session > Ajouter une session enregistrée** : utilise une session du coffre.
- **Session > Exécution multiple** : diffuse les frappes vers tous les
  terminaux visibles.
- **Ctrl+Shift+M** : active ou désactive l'exécution multiple.
- **Ctrl+F** : recherche dans le contenu du terminal.
- **Ctrl+Shift+D** : duplique l'onglet courant.

## Configuration

Les préférences sont enregistrées dans les paramètres Qt de l'utilisateur.
Le coffre de sessions utilise un fichier chiffré local protégé par une phrase
secrète maître.

Les mots de passe et clés privées ne sont jamais intégrés au MSI.

## Développement

### Prérequis

- Windows 10 ou 11
- Python 3.11 ou supérieur
- WiX Toolset 3 pour construire le MSI

### Installation locale

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

### Lancer l'application

```powershell
.\.venv\Scripts\python.exe -m pytermconnect
```

### Vérifier le projet

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check src tests
```

### Construire le MSI

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\build_installer.ps1
```

Le script construit l'exécutable PyInstaller, génère le MSI et crée une somme
SHA-256 dans `dist`.
