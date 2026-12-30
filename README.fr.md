# Nanuk Sync

[English](README.md)

Votre montre Polar en USB, sous Linux, sans compte Polar et sans cloud. Nanuk, c'est l'ours polaire en inuktitut.

- copier les séances, le sommeil, l'activité et la récupération depuis la montre
- les consulter dans une petite application web qui tourne sur votre ordinateur, ou dans le terminal
- suivre sur des semaines ou des mois le sommeil, la fréquence et la variabilité cardiaques la nuit, l'activité et les
  zones cardiaques
- recevoir des conseils sur le sommeil, la récupération et l'activité, avec
  [leurs règles et leurs sources](docs/advice.md) (en anglais)
- tout garder dans un seul fichier de sauvegarde vérifié
- exporter les séances en GPX ou TCX, et les journées en CSV
- régler l'heure, l'alarme, le mode ne pas déranger, les unités, le poids et plus encore

En français et en anglais. Écrit en Python (3.11 ou plus), sans aucune dépendance.

![Une séance dans l'application web : tracé, fréquence cardiaque et altitude](docs/images/session.jpg)

![Le sommeil dans l'application web : phases de la nuit, couchers et fréquence cardiaque](docs/images/sleep.jpg)

*Données inventées, tirées de la [démo](CONTRIBUTING.md#try-it-without-a-watch).*

> [!WARNING]
> Ce projet n'est pas officiel : il n'est ni affilié à Polar Electro, ni approuvé par cette société. Il écrit sur la
> montre par un protocole non documenté. Utilisez-le à vos risques.

## Installer

```sh
git clone https://github.com/Tipiweb/nanuk-sync.git
cd nanuk-sync
pipx install .
sudo cp udev/70-nanuk-sync.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
```

Rebranchez ensuite la montre. La règle udev vous donne accès à la montre et empêche ModemManager de lui parler.

## Utiliser

```sh
nanuk web                       # ouvre l'application web
nanuk sync                      # copie les nouvelles données, corrige l'heure si besoin
nanuk sessions                  # liste les séances
nanuk export -f gpx -o ~/gpx    # les exporte toutes
nanuk days > jours.csv
nanuk advice                    # compare les derniers jours aux recommandations et à votre passé
nanuk records
nanuk backup                    # sauvegarde toutes les données copiées dans un fichier
nanuk settings                  # affiche les réglages et leurs valeurs possibles
nanuk set alarm.time=06:30 alarm.mode=weekdays
```

`nanuk --help` liste les autres commandes. La langue est celle du système ; `--lang fr` ou `--lang en` la change.
L'application web a son propre menu de langue.

Les données sont gardées dans `~/.local/share/nanuk-sync` ; `--dir` permet d'en changer. Chaque appareil y a son
dossier, nommé d'après son numéro de série, et les fichiers effacés de la montre y restent. Avec plusieurs appareils,
ajoutez `--device SÉRIE` avant la commande.

### Changer des réglages

`nanuk set` montre les changements et demande avant d'écrire. Seuls les champs modifiés sont remplacés ; tout le reste
est conservé, même ce que l'outil ne connaît pas. Avant chaque écriture, le fichier précédent est sauvegardé dans
`~/.local/state/nanuk-sync/backups` ; après, le fichier est relu et comparé. Pour annuler un changement :

```sh
nanuk restore ~/.local/state/nanuk-sync/backups/<fichier>
```

Si vous utilisez aussi Polar Flow, sa prochaine synchronisation peut remplacer ces réglages par les siens.

### Sauvegardes

`nanuk backup` écrit un fichier zip avec les données de tous vos appareils et vos anciens réglages, puis le relit pour
le vérifier. `nanuk verify FICHIER` le vérifie plus tard, et `nanuk import FICHIER` le récupère : il ajoute les fichiers
manquants et ne remplace jamais un fichier existant. L'application web fait la même chose dans *Réglages*. Les
sauvegardes ne sont pas chiffrées : gardez-les en lieu sûr.

### Vie privée

L'application web n'écoute que sur `127.0.0.1`, exige le jeton présent dans l'adresse affichée et ne charge rien depuis
internet. C'est aussi pour cela que les tracés n'ont pas de fond de carte. Les données copiées ne sont lisibles que par
votre utilisateur, mais elles ne sont pas chiffrées.

## Appareils reconnus

| Appareil | USB | Lecture | Réglages et heure |
|---|---|---|---|
| Grit X Pro (`INW3N_V2`) | série | testée | heure testée ; réglages réécrits à l'identique, pas encore confirmés à l'écran |
| Autres montres récentes (Vantage, Ignite, Pacer...) | série | devrait marcher | devrait marcher, non testé |
| Loop 2 | HID | testée (la première synchronisation prend quelques minutes) | heure testée ; réglages écrits et relus |
| Autres appareils anciens (Loop, M200, M400, M430, V800...) | HID | devrait marcher, non testé | devrait marcher, non testé |

Vous avez un autre modèle ? [Signalez-le](https://github.com/Tipiweb/nanuk-sync/issues/new/choose), que cela marche ou
non.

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
