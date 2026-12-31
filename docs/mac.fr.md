# Nanuk Sync sur un Mac

[English](mac.md)

Pour une personne qui n'a jamais ouvert le Terminal. Comptez dix minutes la première fois.

> [!NOTE]
> L'installation et la recherche des appareils sont vérifiées sur de vrais Mac, Intel et Apple Silicon, mais **aucune
> montre n'y a encore été branchée**. Si quelque chose ne marche pas, [dites-le nous](#si-ça-ne-marche-pas).

## 1. Installer

Ouvrez le **Terminal** : ⌘ + Espace, tapez `Terminal`, puis Entrée. Copiez-y les lignes ci-dessous l'une après l'autre, avec
Entrée après chacune. Une seule des deux façons suffit.

### Avec Homebrew

Si vous utilisez déjà [Homebrew](https://brew.sh/fr/), sur un Mac à puce Apple, une ligne suffit :

```sh
brew install tipiweb/tap/nanuk-sync
```

Sur un Mac plus ancien à puce Intel, prenez l'autre façon : Homebrew n'a plus de Python tout prêt pour lui.

### Sans Homebrew

La première ligne installe [uv](https://docs.astral.sh/uv/), un outil libre qui s'occupe de Python à votre place :

```sh
curl -LsSf https://astral.sh/uv/install.sh | sh
```

**Fermez le Terminal et ouvrez-le de nouveau**, puis installez Nanuk Sync :

```sh
uv tool install https://github.com/Tipiweb/nanuk-sync/releases/download/v0.2.0/nanuk_sync-0.2.0-py3-none-any.whl
```

## 2. Brancher la montre

Si Polar FlowSync est ouvert, quittez-le : une seule application à la fois peut parler à la montre. Branchez la montre
avec son câble USB, puis :

```sh
nanuk info
```

Vous devez voir le nom de l'appareil, sa batterie et son heure.

## 3. La montre a déjà servi à quelqu'un d'autre ?

Faites-le **avant la première copie**, avec la date à laquelle vous avez commencé à la porter :

```sh
nanuk start-date 2026-12-31
```

Les jours d'avant ne seront ni copiés ni affichés. Rien n'est supprimé de la montre. La même date se change dans
l'application, sous *Réglages*. Le poids, la taille et les autres réglages de la montre restent ceux de l'autre personne :
vérifiez-les au même endroit.

## 4. Voir ses données

```sh
nanuk web
```

L'application s'ouvre dans votre navigateur. Cliquez sur **Synchroniser** ; la première copie peut prendre quelques
minutes sur un Loop 2. Laissez la montre branchée jusqu'au message « fichiers copiés ».

Gardez la fenêtre du Terminal ouverte pendant que vous regardez vos données. Pour arrêter : Ctrl + C dans cette fenêtre.
La fois suivante, `nanuk web` suffit, et la montre n'a pas besoin d'être branchée pour revoir ce qui est déjà copié.

Sur un Loop 2, le sommeil indique l'heure du coucher, celle du lever et les interruptions, sans phases. Il est estimé
d'après les mouvements, et souvent un peu trop long.

## Copier sans y penser

```sh
nanuk auto --install
```

La montre est alors copiée chaque fois que vous la branchez. `nanuk auto --uninstall` arrête cela. L'application et la copie
automatique ne peuvent pas utiliser la montre au même moment : si l'une dit qu'elle est occupée, réessayez un peu plus tard.

## Vos données

Elles restent sur ce Mac, dans `~/Library/Application Support/nanuk-sync`, et ne sont envoyées nulle part. `nanuk backup`
les met dans un seul fichier de sauvegarde.

Pour mettre à jour : `brew upgrade nanuk-sync`, ou avec uv la ligne d'installation de la nouvelle version.

Pour désinstaller : `nanuk auto --uninstall`, puis `brew uninstall nanuk-sync` ou `uv tool uninstall nanuk-sync`, selon la
façon dont vous l'avez installé. Vos données copiées restent ; supprimez
leur dossier si vous n'en voulez plus.

## Si ça ne marche pas

| Ce que vous voyez | À essayer |
|---|---|
| `command not found: nanuk` ou `uv` | fermez le Terminal et ouvrez-le de nouveau |
| « aucune montre Polar trouvée » | essayez un autre port USB, sans multiprise USB ; vérifiez que la montre indique qu'elle charge |
| « impossible d'ouvrir » | quittez Polar FlowSync, arrêtez `nanuk web` dans les autres fenêtres, débranchez et rebranchez |
| « montre occupée » | attendez une minute ; sinon débranchez, redémarrez la montre et rebranchez. Ne la remettez jamais aux réglages d'usine : cela efface ses données |

Toujours bloqué, ou au contraire tout marche ? Les deux nous aident :
[remplissez ce formulaire](https://github.com/Tipiweb/nanuk-sync/issues/new/choose) avec le modèle du Mac, celui de la
montre et le texte affiché, **sans le numéro de série ni vos données**.
