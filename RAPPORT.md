# Scalping XAUUSD — compte rendu des backtests

**Date** : 25 août 2026
**Instrument** : XAUUSD spot (données POLYGON forex via trader.dev)
**Fenêtre** : 16 oct. 2024 → 19 mai 2026 (fin des données), 19 mois
**Backtests exécutés** : 14 · **crédits consommés** : 14 sur 597

---

# 1. En une page

Trois questions étaient posées : dimensionner le TP/SL, choisir l'entrée en
position, ajuster la taille des lots. Voici où chacune atterrit.

| Question | Réponse | Solidité |
|---|---|---|
| TP/SL à 0,01 % | **Le pire réglage possible**, pas le plus prudent | Démontré, 3 backtests concordants |
| Entrée en position | **Aucun signal testé ne bat l'achat simple** | 5 signaux testés |
| Taille des lots | **Non testable sur ce moteur** | Contrainte vérifiée |
| Partir de 10 $ | **Impossible avec ton levier actuel** | Arithmétique du courtier |

Et le chiffre qui résume tout :

```
Meilleure strategie trouvee  : +10,7 %   (repli -18,4 %)
Acheter de l'or et ne rien faire : +68,4 %   (repli -26,8 %)
```

La meilleure stratégie a capté **16 % du mouvement** en subissant **69 % du
repli**. Sur cette période, tout ce qui a été testé fait moins bien que ne
rien faire.

---

# 2. Ce que le moteur impose, et pourquoi c'est déterminant

Avant tout résultat, il faut savoir ce que l'outil sait et ne sait pas
faire. Trois réglages sont **imposés en dur** et ne peuvent pas être
changés — vérifié en tentant de les surcharger.

| Réglage | Valeur forcée | Conséquence |
|---|---|---|
| Commission | 0,05 % par côté | 0,10 % A/R = **4,63 $** sur l'or à 4 631 |
| Taille de position | 100 % de l'equity | Le dimensionnement du lot **disparaît** |
| Marge | 100 / 100 | Levier 1× (vérifié séparément) |

**Le point le plus important du rapport.** Le spread XAUUSD mesuré sur ton
compte MT5 vaut 0,26 à 0,34 $, soit **0,0067 % aller-retour**. Le moteur
facture 0,10 %.

> **Le backtest coûte 15 fois plus cher que la réalité.**

Il ne peut donc pas simuler un scalp serré : à ce tarif, tout TP inférieur
à ~0,5 % est perdant par construction, indépendamment de la stratégie. Le
moteur a servi à autre chose : chercher un **avantage directionnel**, qui
lui ne dépend pas du barème de frais.

Le paramètre `commission` de l'API est accepté puis ignoré — la réponse
renvoie `reason: mcp_parity_profile_commission_0_05`.

**Le dimensionnement du lot n'est pas testable ici, du tout.** Le moteur
engage 100 % de l'equity à chaque trade. Ton bot fait déjà ce que tu
demandais (la mise suit le capital, à 0,25 % de risque), mais aucun
backtest de cette plateforme ne peut le valider ou l'optimiser.

---

# 3. Le TP/SL : ce que disent les données

## 3.1 Le résultat central

Entrées volontairement décorrélées du prix, aucun signal. Seul le TP change.

| TP = SL | Trades | Commission payée | Résultat net |
|---|---|---|---|
| 1 ATR | 12 512 | 10 148 $ | **−99,98 %** |
| 5 ATR | 2 182 | 6 709 $ | −57,6 % |
| 20 ATR | 291 | 612 $ | −22,4 % |

Sur la première ligne, le détail est éloquent :

```
Resultat brut avant frais  :    +151,75 $   ( ≈ zero sur 12 512 trades )
Commission payee           : -10 148,00 $
Resultat net               :  -9 998,00 $
```

**Le brut vaut zéro. La perte est intégralement du coût.** C'est la
prédiction théorique de `PROJET.md` section 4.3, vérifiée sur données
réelles : sans avantage directionnel, l'espérance vaut exactement moins le
coût d'exécution, quel que soit le couple TP/SL.

## 3.2 Ce que ça implique pour ta demande

Si l'espérance vaut −coût par trade, alors le seul levier qui reste est le
**nombre de trades**. Or un TP à 0,01 % vise 0,46 $ dans un marché qui
parcourt 2,51 $ par minute : il déclenche des sorties en rafale et
multiplie les allers-retours.

> Un TP à 0,01 % ne réduit pas le risque. Il **maximise le péage**.

C'est le contraire de l'intuition qui le motivait, et c'est le point le
plus utile à retenir de tout ce travail.

## 3.3 Le réglage retenu dans le bot

`xau_config.py` pose `TP = SL = 7 × le coût mesuré à l'entrée`. En posant
les deux égaux, le seuil de rentabilité se simplifie et le coût disparaît
de l'expression :

```
reussite minimale = (k + 1) / 2k        ->  k = 7  ->  57,1 %
```

Le seuil ne bouge donc plus quand le spread s'élargit, alors qu'un TP fixé
en pourcentage le voyait passer de 78 % à 84 % entre deux mesures espacées
de douze minutes.

---

# 4. L'entrée en position

Cinq signaux testés, géométrie de sortie identique pour que la comparaison
porte sur le signal seul.

| Signal | TF | Trades | Net | Verdict |
|---|---|---|---|---|
| Croisement EMA 20/50 | 15 m | 840 | −103,4 % | invalide (§5) |
| RSI 14 retour moyenne | 15 m | 971 | −51,9 % | invalide (§5) |
| Supertrend 10/3 | 15 m | 685 | −33,0 % | exploitable |
| Cassure Donchian 50 | 15 m | 446 | −104,2 % | invalide (§5) |
| **Donchian 50, long seul** | 15 m | 309 | **+10,7 %** | **propre** |
| *Achat et conservation* | — | 1 | *+68,4 %* | *étalon* |

Le seul résultat positif est le Donchian **long seulement** : +10,7 %,
57 % de réussite, profit factor 1,07, repli maximal 18,4 %.

**Mais il ne constitue pas un avantage.** Sur une période où l'or est passé
de 2 662 $ à 4 483 $, une stratégie qui n'achète jamais à découvert capte
mécaniquement une part de la hausse. Comparée au bon étalon, elle prend
69 % du repli pour 16 % du gain. Acheter et attendre faisait six fois
mieux, sans code, sans surveillance et sans risque d'exécution.

**Aucun avantage directionnel n'a été trouvé.**

---

# 5. Trois défauts trouvés en route

Ils sont détaillés parce que deux d'entre eux invalident des résultats
qu'il aurait été facile de publier tels quels.

## 5.1 Ma ligne de base n'était pas neutre (défaut de méthode)

Les entrées alternaient sur la parité de `bar_index`, avec un garde
« n'entrer qu'à plat ». En marché haussier, les longs atteignent leur
objectif après ~108 barres et bloquent la position ; les déclencheurs longs
suivants sautaient. Résultat : **554 longs pour 1 630 shorts** dans ce qui
devait être un tirage à pile ou face.

La ligne de base était donc structurellement vendeuse dans un marché d'or
haussier — elle ne mesurait plus le coût mais une prise de position à
contresens. Corrigé en alternant sur un compteur d'entrées.

## 5.2 Une cascade de sorties propre au moteur

Le moteur compte plusieurs *fills* pour une même entrée (jusqu'à 39), et
facture la commission sur chacun. Il le signale lui-même
(`cascade_exit_pattern`) et classe le résultat « non fiable » au-delà d'un
seuil.

Conséquence directe : **les compteurs « longs / shorts » comptent des fills,
pas des entrées**. C'est ce qui produisait les répartitions impossibles.

Le patron de trailing que la documentation du moteur recommande — réémettre
`strategy.exit` à chaque barre — déclenche précisément cette cascade.
Il faut émettre la sortie **une seule fois**, sur la barre d'entrée.

## 5.3 Le côté vendeur produit des pertes arithmétiquement impossibles

Le défaut le plus grave, et il est du côté de l'outil.

```
i05  stop a 1 %, levier 1x  ->  perte sur un seul trade : -6 873 $ / 10 000
i11  stop a 1 %, levier 1x  ->  perte sur un seul trade : -8 522 $ / 10 000
```

Un stop à 1 % sur une position à levier 1× ne peut pas coûter 85 % du
compte. Deux runs finissent même avec un capital **négatif**.

Le motif est constant : sur i05, i06, i09 et i11, les pertes aberrantes
sont **toujours** du côté short. Test décisif — la même stratégie Donchian
en long seulement :

| | Donchian long + short | Donchian long seul |
|---|---|---|
| Cascade | 1,64 | **1,00** |
| Perte maximale sur un trade | −8 522 $ | **−172 $** |
| Résultat | −104,2 % | +10,7 % |

Retirer les shorts fait disparaître **les deux** anomalies d'un coup. Je
n'ai pas isolé le mécanisme exact (traitement des stops sur position
vendeuse, ou données aberrantes du flux), mais le constat est net :

> **Tout résultat impliquant des positions vendeuses sur ce moteur est à
> écarter.** Seuls les backtests long seulement sont exploitables.

---

# 6. Partir de 10 $

Calcul sur les spécifications réelles de ton courtier, indépendant du
backtest.

La plus petite position possible sur XAUUSD est 0,01 lot, soit **une once**,
soit 4 631 $ d'or. La marge nécessaire dépend du levier :

| Levier | Marge requise | Compte de 10 $ |
|---|---|---|
| 1:30 | 154,37 $ | impossible |
| **1:100** *(ton compte)* | **46,31 $** | **impossible** |
| 1:200 | 23,16 $ | impossible |
| 1:500 | 9,26 $ | tout juste |

**Avec 10 $ et le levier actuel, le bot ne peut ouvrir aucune position.**
Il faudrait un compte à 1:500, où 10 $ couvrent 9,26 $ de marge — soit 92 %
du capital immobilisé sur un seul trade.

Et même là :

```
Stop a 2,32 $ sur 0,01 lot  =  2,32 $  =  23 % du compte
Cout aller-retour            =  0,31 $  =  3,1 % du compte, par trade

apres 1 perte :  7,68 $
apres 2 pertes :  5,36 $
apres 3 pertes :  3,04 $
apres 4 pertes :  0,72 $
apres 5 pertes :  0,00 $
```

`xau_broker.lot_pour` refuse déjà ces trades : le lot minimum dépasse le
budget de risque. Le comportement est correct — mais il signifie que le bot
**ne tradera pas du tout** avec 10 $.

L'obstacle n'est pas le réglage du bot, c'est la taille du contrat. Un
petit capital et un instrument à 4 600 $ l'once sont incompatibles tant que
la position minimale vaut une once entière.

---

# 7. Ce que je n'ai pas pu faire, et pourquoi

Pour être clair sur les limites de ce travail.

**Le dimensionnement du lot n'a pas été optimisé.** Le moteur force 100 %
de l'equity. Aucune boucle d'itération ne peut faire varier ce paramètre.

**Le scalp serré n'a pas été validé.** La commission forcée à 15× le coût
réel rend toute cible sous 0,5 % perdante par construction. Ce que le
backtest dit d'un TP à 0,01 % est vrai *sur ce moteur*, et l'ordre de
grandeur est le bon, mais le chiffre exact n'est pas transposable à MT5.

**Le côté vendeur est inexploitable** (§5.3), ce qui exclut la moitié des
stratégies possibles.

**Aucun ordre réel n'a été passé.** Le bot MT5 reste en `DRY_RUN = True` et
`AUTORISER_COMPTE_REEL = False`. Le chemin d'envoi a été validé par
`order_check` (retcode 0, requête acceptée par le serveur) mais jamais
exécuté.

---

# 8. Ce qui ressort

Trois constats, par ordre d'importance.

**1. Le coût d'exécution est le seul adversaire mesurable.** Il a été
quantifié deux fois, par deux voies indépendantes — la théorie
(espérance = −coût, vérifiée en simulation) et le backtest (brut ≈ 0,
perte = commission). Toute stratégie doit d'abord le battre, et c'est le
nombre d'allers-retours qui le détermine.

**2. Aucun avantage directionnel n'a été trouvé.** Cinq signaux, aucun ne
bat l'achat simple. Ce n'est pas une preuve qu'il n'en existe pas, mais
c'est le résultat honnête de ce qui a été testé.

**3. Le scalping haute fréquence sur l'or est la configuration qui
maximise le coût.** Petit objectif, marché très volatil, spread du même
ordre de grandeur que la cible.

## Le chemin qui reste ouvert

Le banc d'essai `xau_banc.py` mesure sur ton vrai courtier ce qu'aucun
backtest ne peut donner : le glissement réel, l'élargissement du spread au
moment où le niveau est touché, et le comportement d'exécution. Ces chiffres
manquent encore, et ils sont mesurables en une journée de démo.

C'est la seule pièce du dossier qui ne dépende ni des limites du moteur, ni
d'une hypothèse.

---

# 9. Tous les backtests

Vérifiables sur `https://mcp-api.trader.dev/backtest/<identifiant>`.

| # | Stratégie | TF | Trades | Net | Identifiant | État |
|---|---|---|---|---|---|---|
| i01 | Décorrélée, 1 ATR | 5 m | 12 512 | −99,98 % | `01M0WSQD75YF550ZRNSTTKPNA2` | ok |
| i02 | idem, test commission | 5 m | 12 512 | −99,98 % | `01M0WSRXCZSKR9K2QS5R8YQ7Y2` | ok |
| i03 | Décorrélée, 5 ATR | 5 m | 2 182 | −57,6 % | `01M0WSTABW44SJPFK0NYDTQFWB` | biais §5.1 |
| i04 | Décorrélée, 20 ATR | 5 m | 291 | −22,4 % | `01M0WSTGSMM0JVBHK7TG0KATQV` | biais §5.1 |
| i05 | EMA 20/50 | 15 m | 840 | −103,4 % | `01M0WSVVSV2VVV88F4889QE9D7` | **écarté §5.3** |
| i06 | RSI 14 | 15 m | 971 | −51,9 % | `01M0WSW31H0MHWJWV9HZT0QYRQ` | **écarté §5.3** |
| — | DIAG taille position | 15 m | 1 | −0,18 % | `01M0WSXSE89YNFHN66RVDGB82Z` | ok |
| i07 | Patron corrigé, 5 ATR | 5 m | 2 184 | −57,7 % | `01M0WT0HE39RR0BDGJ55YWK5DY` | biais §5.1 |
| i08 | Compteur (bug if/if) | 5 m | 9 264 | −99,99 % | `01M0WT27NTT9M3Q5KFKDNNDECA` | **bug** |
| i09 | Compteur if/else | 5 m | 2 688 | −67,5 % | `01M0WT3CW0YZ4VW23V3GZHV1T9` | **non fiable** |
| i10 | Supertrend 10/3 | 15 m | 685 | −33,0 % | `01M0WT4MXXWC5TXHBCR129N2K1` | ok |
| i11 | Donchian 50 | 15 m | 446 | −104,2 % | `01M0WT4XA05J54YP8GXJ8T41JR` | **écarté §5.3** |
| **i12** | **Donchian 50 long seul** | 15 m | 309 | **+10,7 %** | `01M0WT5TAPDT8W4XG52KCY7618` | **propre** |
| i13 | Achat/conservation | 15 m | 0 | — | `01M0WT6QB1N2Q76T1NQAHP68ES` | méthode |
| i14 | Achat/conservation v2 | 15 m | 0 | — | `01M0WT79V5GTXHQG387253519V` | méthode |

L'étalon achat/conservation (**+68,4 %**, repli −26,8 %) a finalement été
calculé sur l'historique D1 du terminal MT5, les deux tentatives de backtest
n'ayant rien comptabilisé faute de position soldée.

Les sources Pine sont dans `backtests/`. Le détail des mesures et le
raisonnement derrière chaque réglage sont dans `PROJET.md`.

---

# 10. La mesure qui tranche — 11 heures, 5 422 trades réels

Séance du 26/08/2026 sur démo Pepperstone, trois géométries de sortie
tournant **en parallèle** sur le même marché, chacune avec son numéro
magique. Sens tiré à pile ou face, aucun signal directionnel.

## 10.1 Le résultat

| Bras | TP / SL | Trades | Trades/h | Réussite | Point mort | Par heure |
|---|---|---|---|---|---|---|
| `asym5` | 0,46 / 2,31 | 3 785 | 342 | **76,9 %** | 83,4 % | **−52,94 €** |
| `neutre` | 2,31 / 2,31 | 1 110 | 100 | 45,3 % | 50,0 % | −17,92 € |
| `asym2` | 2,31 / 4,62 | 527 | 48 | 61,5 % | 66,7 % | −15,03 € |

Compte : 50 000 € → **49 027 €**, soit −1,95 % en onze heures.
Aucune commission (compte Standard), aucun swap.

## 10.2 La prédiction était exacte

C'est le chiffre le plus important du dossier.

```
asym5   reussite observee   76,9 %
        reussite prevue     76,9 %      (l - spread) / (t + l)
```

Sur **3 785 trades**, l'écart entre la formule et la mesure est nul à la
décimale. Les trois bras confirment aussi l'espérance :

| Bras | Mesuré / trade | Coût théorique | Écart |
|---|---|---|---|
| `asym5` | −0,1549 € | −0,1519 € | **0,2 σ** |
| `neutre` | −0,1789 € | −0,1524 € | 0,5 σ |
| `asym2` | −0,3160 € | −0,1539 € | 1,3 σ |

**L'espérance vaut le coût d'exécution, et rien d'autre.** Prédit
section 4.3, vérifié ici sur des ordres réels, sur trois géométries à la
fois.

## 10.3 Les trois bras sont sous leur point mort

| Bras | Réussite | Point mort | Écart |
|---|---|---|---|
| `asym5` | 76,9 % | 83,4 % | **−10,68 σ** |
| `neutre` | 45,3 % | 50,0 % | −3,12 σ |
| `asym2` | 61,5 % | 66,7 % | −2,53 σ |

Aucune géométrie ne dégage d'avantage. Le taux de réussite monte bien
quand on éloigne le stop — 45 %, 62 %, 77 % — mais le point mort monte
exactement autant. C'est un curseur entre *gagner souvent petit* et
*gagner rarement gros*, pas un levier sur le résultat.

## 10.4 Ce que 50 minutes racontaient, et ce que 11 heures démentent

Une première séance de 50 minutes avait donné `asym5` gagnant à
+19,18 €/h, avec 87,2 % de réussite — au point que le script signalait
un écart de 3,9 σ au coût théorique, et que la conclusion « la théorie
est fausse » semblait s'imposer.

| Échantillon | Trades | Réussite | Écart au point mort |
|---|---|---|---|
| 50 premières minutes | 171 | 87,7 % | **+1,52 σ** |
| Les 11 heures | 3 785 | 76,9 % | **−10,68 σ** |

**Le même bras, mesuré 22 fois plus longtemps, revient exactement sur la
prédiction.** Les 87,7 % n'étaient pas un avantage : c'était un
échantillon de 171 trades.

C'est le piège central de cette géométrie. Un réglage qui gagne trois
fois sur quatre produit des séries gagnantes longues et convaincantes.
Il faut des milliers de trades pour que les rares pertes — cinq fois
plus grosses — reprennent leur place dans la moyenne.

## 10.5 Le classement final

```
cout d'execution paye par heure
  asym2     -7,32 EUR/h    (48 trades/h)
  neutre   -15,27 EUR/h   (100 trades/h)
  asym5    -51,90 EUR/h   (342 trades/h)
```

Le bras le plus rapide est le plus coûteux, dans un rapport de 7 pour 1.
**La quantité de trades n'est pas une force : c'est le multiplicateur du
péage.** Sur un actif où l'espérance par trade vaut moins le spread,
tripler la cadence triple la perte horaire.
