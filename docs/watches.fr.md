# Les montres testées

[English](watches.md)

Deux appareils ont été essayés pour de vrai, un seul de chaque. Pour tous les autres modèles, nous n'avons qu'une supposition :
[votre retour](#signaler-votre-montre) peut la remplacer par un fait, que cela marche ou non.

| Appareil | USB | État |
|---|---|---|
| Grit X Pro | série | **marche**, sur une montre |
| Loop 2 | HID | **marche**, sur un bracelet |
| Autres montres récentes (Vantage, Ignite, Pacer...) | sans doute série | personne n'a essayé |
| Autres appareils anciens (Loop, M200, M400, M430, V800...) | sans doute HID | personne n'a essayé |

Les deux ont été essayés en décembre 2026, sous Linux. Sur Mac, la recherche des appareils est vérifiée sur de vrais ordinateurs,
mais aucune montre n'y a encore été branchée.

## Ce qui a été vérifié

*Testé* veut dire fait sur le vrai appareil, en regardant le résultat. *Absent* veut dire que celui que nous avons essayé n'avait
pas ces données.

| | Grit X Pro | Loop 2 |
|---|---|---|
| Nom qu'il se donne | `Polar INW3N_V2` | `Polar Loop 2` |
| Copie par USB | testée ; moins d'une minute la première fois | testée ; quelques minutes la première fois |
| Copie par Bluetooth (Linux) | testée, expérimentale | pas essayée |
| Pas et activité | testés | testés |
| Sommeil | testé, avec ses phases | testé, [estimé sans phases](#le-sommeil-sans-phases) |
| Séances, export GPX et TCX | testés | absents |
| Cœur, variabilité et respiration la nuit | testés | absents |
| Cœur au fil de la journée | testé | absent |
| Mise à l'heure | testée | testée |
| Changer l'heure de l'alarme | testé, vu à l'écran | testé, relu sur le bracelet |
| Autres réglages | 23 réglages en tout ; les autres seulement réécrits à l'identique | 13 réglages en tout ; les autres pas changés un par un |
| Importer un itinéraire GPX | testé une fois, vu à l'écran ; [expérimental](../README.fr.md#itinéraires) | sans objet |

La balance Polar Balance est à part : voir [weight.md](weight.md) (en anglais).

### Le sommeil sans phases

Certains appareils, comme le Loop 2, n'écrivent pas le résumé de sommeil de la montre. Nanuk estime alors le sommeil à partir des
classes d'activité : coucher, lever et interruptions, sans phases. Comparée au résumé sur dix nuits d'une montre, l'estimation
était environ 15 à 60 minutes plus longue.

## Essayer la vôtre

Ces commandes ne font que lire. `--no-clock` empêche la copie de mettre la montre à l'heure :

```sh
nanuk info
nanuk ls /
nanuk sync --no-clock
```

Ouvrez ensuite `nanuk web` et comparez une nuit, une journée de pas et une séance avec ce que montre la montre ou Polar Flow. Le
bouton *Synchroniser* de la page met la montre à l'heure si elle est décalée.

Changer les réglages d'un modèle que personne n'a essayé est à vos risques. Commencez par l'heure de l'alarme, et regardez
l'écran de la montre.

## Signaler votre montre

**[Remplissez la fiche](https://github.com/Tipiweb/nanuk-sync/issues/new?template=device.yml)**, en français ou en anglais. « Il ne se
passe rien » est aussi un retour utile.

Retirez le numéro de série de ce que vous collez, et **ne joignez jamais de fichiers de votre montre** : ils contiennent des données
de santé et des lieux.
