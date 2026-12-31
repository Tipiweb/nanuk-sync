# Nanuk Sync

[English](README.md)

Votre montre Polar en USB, sous Linux et macOS (et en Bluetooth sous Linux, expérimental), sans compte Polar et sans cloud. Nanuk, c'est l'ours polaire en
inuktitut.

- copier les séances, le sommeil, l'activité et la récupération depuis la montre
- les consulter dans une petite application web qui tourne sur votre ordinateur, ou dans le terminal
- s'ouvrir sur un accueil en widgets que vous arrangez, avec une phrase simple sur votre dernière nuit, comparée à votre
  propre passé
- suivre sur des semaines ou des mois le sommeil, la fréquence et la variabilité cardiaques la nuit, la respiration la
  nuit, l'activité et les zones cardiaques
- résumer une semaine ou un mois calendaire à côté du précédent, dans le terminal ou sur une page imprimable
- recevoir des conseils sur le sommeil, la récupération et l'activité, avec
  [leurs règles et leurs sources](docs/advice.md) (en anglais)
- voir votre cœur au fil d'une journée, d'après ce que la montre [mesure toute seule](docs/heart.md)
- suivre votre poids avec une balance Polar Balance associée, et garder les pesées avec vos propres données
  ([docs/weight.md](docs/weight.md), en anglais)
- voir ce qui est inhabituel pour vous, d'après votre propre passé
- poser des questions sur vos données et obtenir des [réponses calculées](docs/ask.md), par des menus ou avec vos mots (en
  option, avec une IA qui tourne sur votre ordinateur)
- tout garder dans un seul fichier de sauvegarde vérifié
- exporter les séances en GPX ou TCX, et les journées en CSV
- voir les itinéraires de la montre, en ajouter un depuis un fichier GPX, les exporter ou les retirer (expérimental)
- régler l'heure, l'alarme, le mode ne pas déranger, les unités, le poids et plus encore

En français et en anglais. Écrit en Python (3.11 ou plus), sans aucune dépendance.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/home-dark.fr.jpg">
  <img alt="L'accueil : des widgets pour la dernière nuit, le cœur, la respiration, l'activité, le poids et la dernière séance" src="docs/images/home.fr.jpg">
</picture>

![Une séance : tracé, fréquence cardiaque, altitude et vitesse](docs/images/session.fr.jpg)

![Le sommeil : phases de la nuit, heures de coucher et de réveil](docs/images/sleep.fr.jpg)

**[Essayez-la dans votre navigateur](https://tipiweb.github.io/nanuk-sync/)**, avec les mêmes données inventées et sans rien installer.

> [!WARNING]
> Ce projet n'est pas officiel : il n'est ni affilié à Polar Electro, ni approuvé par cette société. Il écrit sur la
> montre par un protocole non documenté. Utilisez-le à vos risques.

## Installer

**Sur un Mac**, suivez le [guide pas à pas](docs/mac.fr.md), même sans jamais avoir ouvert le Terminal. Avec
[Homebrew](https://brew.sh/fr/) et une puce Apple, une ligne suffit : `brew install tipiweb/tap/nanuk-sync`.

**Sous Linux**, l'un de ces deux moyens suffit.

Le [paquet .deb](docs/linux.md) (guide en anglais), sur Debian 12 ou Ubuntu 24.04 et plus récents, installe la commande, la
règle udev et une icône qui ouvre Nanuk dans sa propre fenêtre. Téléchargez-le depuis la
[dernière version](https://github.com/Tipiweb/nanuk-sync/releases/latest) et double-cliquez dessus.

Ou utilisez [uv](https://docs.astral.sh/uv/getting-started/installation/) (ou `pipx install` avec la même adresse) :

```sh
uv tool install https://github.com/Tipiweb/nanuk-sync/releases/download/v0.2.0/nanuk_sync-0.2.0-py3-none-any.whl
curl -LO https://github.com/Tipiweb/nanuk-sync/releases/download/v0.2.0/70-nanuk-sync.rules
sudo cp 70-nanuk-sync.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
```

Rebranchez ensuite la montre. La règle udev vous donne accès à la montre et empêche ModemManager de lui parler.

Pour installer la version en cours de développement : `uv tool install git+https://github.com/Tipiweb/nanuk-sync`.
`uv tool uninstall nanuk-sync` désinstalle le programme et laisse vos données.

## Utiliser

```sh
nanuk web                       # ouvre l'application web
nanuk app                       # la même dans sa propre fenêtre (Linux)
nanuk sync                      # copie les nouvelles données, corrige l'heure si besoin
nanuk sync --bluetooth          # copie sans câble depuis une montre associée (Linux, expérimental)
nanuk auto                      # copie tout seul, chaque fois que la montre est branchée
nanuk sessions                  # liste les séances
nanuk export -f gpx -o ~/gpx    # les exporte toutes
nanuk days > jours.csv
nanuk heart                     # fréquence cardiaque au fil du dernier jour mesuré
nanuk weight                    # liste les pesées, --weigh en ajoute une, --remove ID en retire une
nanuk advice                    # compare les derniers jours aux recommandations et à votre passé
nanuk ask "Est-ce que je dors assez ?"   # calculé par Nanuk ; l'IA locale lit seulement la question
nanuk records
nanuk report                    # résume la semaine à côté de la précédente (--month pour le mois)
nanuk backup                    # sauvegarde toutes les données copiées dans un fichier
nanuk start-date 2026-12-31     # ignore les jours avant cette date (rien n'est supprimé)
nanuk settings                  # affiche les réglages et leurs valeurs possibles
nanuk set alarm.time=06:30 alarm.mode=weekdays
nanuk routes                    # liste les itinéraires de la montre
nanuk import-route trace.gpx    # importe un fichier GPX comme itinéraire (expérimental)
```

`nanuk --help` liste les autres commandes. La langue est celle du système ; `--lang fr` ou `--lang en` la change.
L'application web a son propre menu de langue.

Les données sont gardées dans `~/.local/share/nanuk-sync` sous Linux et dans
`~/Library/Application Support/nanuk-sync` sur un Mac ; `--dir` permet d'en changer. Chaque appareil y a son
dossier, nommé d'après son numéro de série, et les fichiers effacés de la montre y restent. Avec plusieurs appareils,
ajoutez `--device SÉRIE` avant la commande. Une date de début (`nanuk start-date 2026-12-31`, `nanuk start-date --clear`
pour l'enlever, aussi dans l'application web sous *Réglages*) masque et ignore les jours qui la précèdent, utile pour une
montre qui a eu un précédent propriétaire : rien n'est jamais supprimé, ni sur la montre ni sur l'ordinateur, et une
sauvegarde contient toujours tout.

### Copie automatique

`nanuk auto` tourne jusqu'à Ctrl+C et copie chaque montre une fois quand elle est branchée, puis de nouveau après
six heures ; une montre occupée ou débranchée est réessayée plus tard, et une notification de bureau termine une
copie quand c'est simple. `nanuk auto --install` la lance à l'ouverture de session, et `nanuk auto --uninstall`
enlève cela. Pendant que la copie automatique tourne, l'application web ne peut pas utiliser la montre, et
réciproquement : un port est ouvert de façon exclusive.

### Bluetooth

Sous Linux, `nanuk sync --bluetooth` copie sans câble depuis une montre récente, dans le même dossier qu'en USB.
Associez d'abord la montre : fermez Polar Flow sur le téléphone et coupez son Bluetooth, choisissez *Associer et
synchroniser téléphone* sur la montre, puis la montre dans les réglages Bluetooth de l'ordinateur.

- Nanuk annonce une synchronisation à la montre, comme Polar Flow, puis ne fait que lire : l'heure, les réglages et les
  itinéraires demandent toujours le câble, et `nanuk auto` passe par l'USB.
- Dans l'application web, *Synchroniser* passe par le câble si la montre est branchée, sinon par le Bluetooth si elle est
  associée. *Réglages* permet de rester en USB.
- Si la montre est injoignable, ouvrez de nouveau *Associer et synchroniser téléphone*.
- Si la connexion est perdue, les fichiers déjà copiés sont gardés, et la copie suivante ne relit pas les jours passés.
- La première copie parcourt tous les jours de la montre et prend plusieurs minutes. Les suivantes, en Bluetooth, ne
  regardent que les derniers jours, ceux qui manquent sur l'ordinateur et les fichiers qui ont grandi.
- La journée en cours peut être incomplète. Une copie suivante la complète.

**Expérimental** : une Grit X Pro a donné tous ses fichiers, 305 jours et 5,8 Mo, en moins de sept minutes, et les jours
passés étaient les mêmes qu'en USB. La copie suivante a pris 37 secondes. Aucune autre montre n'a été essayée. On ne
sait pas si cela change ce que Polar Flow copie ensuite.

### Changer des réglages

`nanuk set` montre les changements et demande avant d'écrire. Seuls les champs modifiés sont remplacés ; tout le reste
est conservé, même ce que l'outil ne connaît pas. Avant chaque écriture, le fichier précédent est sauvegardé dans
`~/.local/state/nanuk-sync/backups` sous Linux, dans le dossier `backups` du dossier de données sur un Mac ; après, le
fichier est relu et comparé. Pour annuler un changement :

```sh
nanuk restore ~/.local/state/nanuk-sync/backups/<fichier>
```

Si vous utilisez aussi Polar Flow, sa prochaine synchronisation peut remplacer ces réglages par les siens.

### Itinéraires

Sur les montres qui le permettent (connu : Grit X Pro), `nanuk import-route FICHIER.gpx` écrit une
trace GPX comme itinéraire et demande avant d'écrire ; `nanuk routes` les liste, `nanuk export-route
NUMÉRO -o FICHIER.gpx` en réécrit un dans un fichier, et `nanuk remove-route NUMÉRO` en retire un
après avoir demandé. Les traces de plus de 500 points sont simplifiées, et la longueur reste celle
de la trace d'origine.

La page *Itinéraires* de l'application web fait la même chose : elle dessine chaque itinéraire avec son dénivelé et ses
altitudes, et montre un fichier GPX avant de l'envoyer. Komoot, Visorando et la plupart des sites de randonnée savent
exporter des fichiers GPX.

**Expérimental** : essayé une fois, sur une seule Grit X Pro. La montre affiche bien le
nouvel itinéraire, mais il n'y était pas quand nous avons regardé d'abord, seulement plus tard le même jour. Entre les
deux, elle a refusé certaines demandes en se disant occupée, sans que nous sachions pourquoi.

### Sauvegardes

`nanuk backup` écrit un fichier zip avec les données de tous vos appareils et vos anciens réglages, puis le relit pour
le vérifier. `nanuk verify FICHIER` le vérifie plus tard, et `nanuk import FICHIER` le récupère : il ajoute les fichiers
manquants et ne remplace jamais un fichier existant. L'application web fait la même chose dans *Réglages*. Sans option
de chiffrement, les sauvegardes ne sont pas chiffrées : gardez-les en lieu sûr.

#### Sauvegardes chiffrées

Installez [age](https://age-encryption.org) (`apt install age` ou `brew install age`), puis indiquez un ou plusieurs
destinataires publics. Cet exemple en utilise deux ; remplacez les valeurs inventées par vos propres clés publiques :

```sh
nanuk backup --recipient age1... --recipient age1yubikey1... backup.zip.age
nanuk verify backup.zip.age --identity key.txt
nanuk import backup.zip.age --identity key.txt
```

`--recipients-file FICHIER` transmet un fichier de destinataires à `age -R`, et les plugins age comme age-plugin-yubikey
prennent en charge les clés matérielles. Ne mettez jamais de clé privée `AGE-SECRET-KEY-...` sur une ligne de commande :
`--identity` désigne un fichier. Sans FICHIER, le nom proposé finit par `.zip.age`. Un fichier existant n'est jamais
remplacé. Le zip est vérifié avant le chiffrement, dans un dossier temporaire privé supprimé ensuite, comme lors du
déchiffrement ; après le chiffrement, seules la présence et la taille du fichier sont vérifiées : `nanuk verify` fait le
contrôle complet. Avec un seul destinataire, Nanuk avertit sans bloquer : perdre cette clé, c'est perdre la sauvegarde.
Ajoutez un second destinataire et gardez les deux clés séparément. Les clés matérielles n'ont pas encore été essayées
avec une vraie clé.

### Questions sur vos données

`nanuk ask` et l'assistant de l'*Accueil* calculent une réponse à partir de quelques choix : une mesure, un calcul, une
période et, pour les séances, un sport. Les menus se passent d'IA : `nanuk ask --metric sleep --period last_28_days`.
Pour demander avec vos mots (« comment je vais ? », « je dors mieux après le sport ? », puis « et en mai ? »), installez
vous-même [Ollama](https://ollama.com) et un modèle ; Nanuk n'en télécharge jamais. Le modèle, sur votre ordinateur
seulement, fait alors juste ces choix : il reçoit votre question et la précédente, les noms des mesures et de vos sports,
et les mois possibles, jamais une valeur, et il n'écrit rien de ce qui est affiché. `nanuk ask --prompt "…"`
montre exactement ce qu'il recevrait. Il peut encore mal lire une question : chaque réponse commence par ce qui a été
compris, et les menus la corrigent. Ce n'est pas un avis médical.

### Vie privée

L'application web n'écoute que sur `127.0.0.1`, exige le jeton présent dans l'adresse affichée et ne charge rien depuis
internet. C'est aussi pour cela que les tracés n'ont pas de fond de carte. Les données copiées ne sont lisibles que par
votre utilisateur, mais elles ne sont pas chiffrées.

## Appareils reconnus

| Appareil | État |
|---|---|
| Grit X Pro | **marche** : copie, heure, alarme ; Bluetooth et itinéraires GPX expérimentaux |
| Loop 2 | **marche** : copie, heure, alarme ; sommeil estimé, sans phases |
| Autres montres récentes (Vantage, Ignite, Pacer...) | devrait marcher, personne n'a essayé |
| Autres appareils anciens (Loop, M200, M400, M430, V800...) | devrait marcher, personne n'a essayé |

Un seul appareil de chaque a été essayé, sous Linux ; aucune montre n'a encore été branchée sur un Mac.
[Les montres testées](docs/watches.fr.md) dit ce qui a été vérifié sur chacune, et comment essayer la vôtre sans rien y changer.

Vous avez un autre modèle ? [Signalez-le](https://github.com/Tipiweb/nanuk-sync/issues/new?template=device.yml), que cela marche
ou non.

## Contribuer

Les traductions, les retours sur d'autres modèles et le code sont les bienvenus, en français ou en anglais : voir
[CONTRIBUTING.md](CONTRIBUTING.md). La suite prévue est dans [ROADMAP.md](ROADMAP.md) et le langage de la montre dans
[docs/protocol.md](docs/protocol.md) (documents en anglais).

## Remerciements

Aux projets qui ont documenté ces montres les premiers : [cmaion/polar](https://github.com/cmaion/polar),
[loophole](https://github.com/rsc-dev/loophole), [bipolar](https://github.com/pcolby/bipolar), et à Polar pour son
[SDK Bluetooth](https://github.com/polarofficial/polar-ble-sdk). Aucun code de ces projets n'est repris ici.

## Licence

[MIT](LICENSE). Polar, Grit X et Loop sont des marques de Polar Electro Oy.
