# Scalping XAUUSD sur MetaTrader 5 — synthèse

Document de référence du second bot du dépôt : décisions, mesures, calculs.
Le premier bot (actions de la zone euro chez IBKR) est documenté dans
[PROJET.md](PROJET.md) ; les deux ne partagent que le fichier `.env` et
les notifications ntfy.

---

# 1. La demande initiale

> Un bot de scalping sur XAUUSD, avec un take profit et un stop loss très
> petits, du type 0,01 %, qui ajuste lui-même la taille du lot en fonction
> des fonds qui montent et descendent.

Trois briques : un connecteur MetaTrader 5, des sorties très serrées, et un
dimensionnement proportionnel au capital. La première et la troisième ne
posent aucune difficulté. La deuxième ne peut pas fonctionner, et la
section 4 explique pourquoi — non par prudence, mais par arithmétique.

Un quatrième élément manquait à la demande : **le signal d'entrée**. Le TP
et le SL décrivent les sorties ; rien ne disait ce qui déclenche un trade.
C'est pourtant là que se joue la totalité du résultat (section 4.3).

---

# 2. Architecture

```
Terminal MetaTrader 5 (local, compte connecté à la main)
       ↓ paquet officiel MetaTrader5, Windows uniquement
xau_broker.py
   • résolution du symbole or (suffixe variable selon le courtier)
   • médiane glissante du spread sur 40 ticks
   • conversion prix → devise du compte  (order_calc_profit)
   • taille de lot par risque fractionnaire
   • envoi des ordres, TP et SL posés côté serveur
   • rapprochement des positions closes depuis l'historique
       ↓
xau_banc.py
   • sens tiré à pile ou face          ← aucun signal, voir section 6
   • TP = SL = 7 × le coût mesuré à l'entrée
   • garde-fous : spread, horaires, quota, coupe-circuit, durée
   • journal CSV avec coût théorique et glissement réel
       ↓
logs/xau_trades.csv
```

| Fichier | Rôle |
|---|---|
| `xau_config.py` | Tous les réglages, avec le raisonnement en commentaire |
| `xau_broker.py` | Connecteur MT5, ordres, dimensionnement, journal |
| `xau_banc.py` | Banc d'essai et boucle principale |
| `diag_xauusd.py` | Mesure de faisabilité, ne passe aucun ordre |

---

# 3. La mesure

`diag_xauusd.py`, 25/08/2026, compte MetaQuotes-Demo, XAUUSD à 4 631,73 USD.

## 3.1 Le contrat

| Élément | Valeur |
|---|---|
| Taille du contrat | 100 onces / lot |
| Décimales | 2 — 1 point = 0,01 USD |
| Lot minimum / pas | 0,01 |
| Distance minimale SL/TP | **0 point** |
| Marge pour 1 lot | 3 977 EUR (levier 1:100) |
| Swap overnight | long −12,6 / short −4,6 |

La distance minimale à zéro est le seul point favorable du dossier : chez
un courtier qui impose 20 à 50 points, un TP de 46 points serait rejeté
avant même d'être évalué (erreur 10016).

## 3.2 Le spread, mesuré et non déclaré

Sur 20 secondes d'échantillonnage en direct, deux passages :

| Passage | Minimum | Médiane | Maximum |
|---|---|---|---|
| 17h04 | 0,20 USD | 0,31 USD | 0,50 USD |
| 17h16 | 0,14 USD | 0,26 USD | 0,48 USD |

Le spread **triple en vingt secondes**. Un TP fixé à l'avance en
pourcentage du prix ignore cette variation ; c'est pour cette raison que
le bot le recalcule à chaque entrée (section 5.1).

## 3.3 La volatilité

Sur 240 minutes cotées : amplitude moyenne d'une bougie M1 **2,96 USD**,
médiane **2,51 USD**. 240 minutes sur 240 dépassent l'objectif de 0,46 USD.

Autrement dit, l'objectif tient 5,4 fois dans le bruit d'une seule minute.

---

# 4. Pourquoi 0,01 % ne peut pas fonctionner

## 4.1 Le calcul direct

0,01 % de 4 631,73 USD = **0,46 USD**, soit 46 points. Le spread médian
vaut 0,26 à 0,31 USD. L'objectif de gain fait donc 1,5 fois le coût.

Avec un TP et un SL à égale distance, le coût est payé **deux fois** : il
ampute le gain et creuse la perte.

```
Trade gagnant :  +0,46 − 0,31 = +0,15 USD
Trade perdant :  −0,46 − 0,31 = −0,77 USD
```

Point mort : 0,77 / (0,15 + 0,77) = **83,5 % de trades gagnants**.
Au spread plus favorable de 0,26 USD, il faut encore 78 %.

## 4.2 Ce qui est atteignable

Sur un marché sans direction privilégiée, la probabilité de toucher le TP
avant le SL est donnée par la ruine du joueur :

```
p = SL / (TP + SL)
```

Pour un TP et un SL égaux, p = 50 %. Vérifié par simulation sur des
dizaines de milliers de trajectoires : 49,6 à 49,7 % mesurés contre 50 %
théoriques.

L'écart entre les 83,5 % requis et les 50 % atteignables est la perte
structurelle. Elle ne vient pas d'un mauvais réglage : elle vient du fait
que 0,46 USD est du même ordre de grandeur que le coût de la transaction.

## 4.3 Le résultat général

En posant le taux requis à égalité avec le taux atteignable, le coût se
simplifie et il reste :

```
taux requis     = (SL + coût) / (TP + SL)
taux atteignable =  SL        / (TP + SL)
                   ─────────────────────
manque           =  coût      / (TP + SL)          toujours strictement positif
```

Et l'espérance par trade vaut :

```
E = -coût,  quel que soit le couple (TP, SL)
```

Vérifié numériquement sur cinq couples très différents — symétriques, TP
serré, SL serré, ratio 1:3 — l'espérance simulée tombe à −0,310 USD dans
les cinq cas, pour un coût de 0,310 USD.

**Ce résultat est le cœur du dossier.** Sans avantage directionnel, on perd
exactement le coût d'exécution à chaque aller-retour, et aucun réglage de
TP ou de SL n'y change quoi que ce soit. Le seul levier est le **nombre**
d'allers-retours.

Or c'est précisément ce que fait un TP à 0,01 % : en visant 0,46 USD dans
un marché qui parcourt 2,51 USD par minute, il déclenche des sorties en
rafale et multiplie le nombre de fois où le péage est payé. **La demande
initiale ne réduit pas le risque : elle maximise le coût.**

## 4.4 Où cela redevient jouable

| Objectif | Distance | Gain net | Perte nette | Réussite minimale |
|---|---|---|---|---|
| 0,01 % | 0,46 USD | +0,15 | −0,77 | **83,5 %** ← demandé |
| 0,02 % | 0,93 USD | +0,62 | −1,24 | 66,7 % |
| 0,05 % | 2,32 USD | +2,01 | −2,63 | 56,7 % |
| 0,10 % | 4,63 USD | +4,32 | −4,94 | 53,3 % |
| 0,20 % | 9,26 USD | +8,95 | −9,57 | 51,7 % |

Aucune de ces lignes n'est gagnante sans signal : toutes ont une espérance
de −0,31 USD. Ce que la colonne de droite mesure, c'est **l'avantage que
le signal devra fournir** — 33,5 points de pourcentage au-dessus du hasard
pour la première ligne, 3,3 pour la dernière.

---

# 5. Le piège du TP serré et du SL large

Réglage souvent proposé pour « améliorer le taux de réussite » : TP à
0,01 % (0,46 USD), SL à 0,10 % (4,63 USD).

```
taux atteignable = (4,63 - 0,31) / (0,46 + 4,63) = 84,9 %
point mort       =  4,63        / (0,46 + 4,63) = 91,0 %
```

Le compteur affiche donc **plus de huit trades gagnants sur dix**, et le
compte baisse quand même : il en faudrait 91 %. L'espérance reste
−0,31 USD par trade, comme partout ailleurs (section 4.3).

> **Correction du 26/08/2026.** Ces deux taux étaient d'abord donnés à
> 91,0 % et 97,1 %, calculés avec un demi-spread. La mesure en conditions
> réelles a tranché : sur un achat, MetaTrader exécute au **Ask** mais
> déclenche TP et SL sur le **Bid**. La position démarre donc un spread
> **entier** en arrière dans le repère où les barrières sont lues, et la
> formule correcte est :
>
> ```
> réussite atteignable = (SL - spread) / (TP + SL)
> ```
>
> L'écart entre les deux cadres — `spread / (TP + SL)` — est inchangé, et
> c'est lui qui porte la conclusion. Mais les taux absolus étaient
> optimistes d'un demi-spread, et le taux de réussite d'un TP serré est
> plus bas que ce qui était écrit ici. Voir section 11.

Concrètement, sur 100 trades : 91 gains de 0,15 USD = +13,65, neuf pertes
de 4,94 USD = −44,46. Net −30,81 USD, soit exactement 100 × le coût.

C'est le mode d'échec le plus coûteux, parce que c'est le seul qui
*ressemble* à une réussite pendant des semaines. Le réglage `RATIO_SL_TP`
de `xau_config.py` permet de le reproduire volontairement sur compte démo ;
il vaut 1,0 par défaut.

---

# 6. Ce que fait le bot à la place

## 6.1 Aucun signal, et c'est délibéré

Le banc d'essai tire le sens à pile ou face.

L'objet n'est pas de gagner mais d'établir la ligne de base. La section 4.3
prédit une perte égale au coût d'exécution ; le banc mesure ce que ce coût
vaut **réellement** chez ce courtier, glissement et élargissement du spread
compris — deux postes qu'aucun calcul ne donne à l'avance.

Sans ce chiffre, un futur signal qui perd 3 % par mois reste indiscernable
d'un bon signal payé trop cher. C'est la démarche du reste du dépôt : dans
[PROJET.md](PROJET.md), chaque seuil vient d'une mesure et non d'une
intuition.

Le bilan de fin de séance compare directement les deux :

```
Résultat réel        −xx,xx EUR
Coût théorique       −xx,xx EUR
Écart inexpliqué     −xx,xx EUR   ← glissement et élargissement
```

## 6.2 Le TP suit le coût, pas le prix

Plutôt qu'un pourcentage figé, le bot pose `TP = SL = k × coût mesuré`.
En posant les deux égaux, le seuil de rentabilité se simplifie :

```
réussite minimale = (k + 1) / 2k
```

**Le coût disparaît de l'expression.** C'est tout l'intérêt de la
formulation : le seuil à battre ne bouge plus quand le spread s'élargit,
alors qu'un TP fixé en pourcentage le voit grimper à chaque à-coup.

| k | Seuil | k | Seuil |
|---|---|---|---|
| 2 | 75,0 % | 7 | **57,1 %** ← retenu |
| 3 | 66,7 % | 10 | 55,0 % |
| 5 | 60,0 % | 15 | 53,3 % |

Retenu : **7**. En dessous, le seuil reste au-dessus de 60 %, ce qu'aucun
signal ne tient durablement. Au-dessus, la position dure trop longtemps
pour mériter encore le nom de scalping, et le swap entre dans le calcul.

Un plancher de 0,05 % double la garde quand le spread se resserre
anormalement. À un spread de 0,34 USD, les deux bornes coïncident presque :
7 × 0,34 = 2,38 USD contre 2,32 USD pour le plancher.

## 6.3 La taille du lot suit le capital

```
lot = (capitaux propres × 0,25 %) / (distance SL × valeur du point)
```

La mise monte avec le compte et descend avec lui : une série de pertes
réduit mécaniquement la taille des trades suivants. C'était la demande
initiale, et c'est aussi ce qui empêche une mauvaise série de dégénérer.

Le lot est arrondi **par le bas** au pas du courtier — jamais plus de
risque que le budget. Si même le lot minimum dépasse le budget, le trade
est abandonné plutôt que réduit de force.

---

# 7. Deux pièges de l'API MetaTrader 5

Les deux sont silencieux : aucune erreur, aucun log, un résultat faux.

## 7.1 `trade_tick_value` n'est pas converti dans la devise du compte

C'est le champ que la quasi-totalité des tutoriels utilise pour convertir
un mouvement de prix en argent. Sur ce flux :

| Source | Valeur d'un mouvement de 1 USD sur 1 lot |
|---|---|
| Dérivé de `trade_tick_value` | 10,00 |
| `order_calc_profit` (serveur) | **85,69 EUR** |

Facteur **8,6**. Le compte est en EUR, l'or coté en USD, et `tick_value`
reste exprimé sans la conversion. Une taille de lot calculée dessus serait
huit fois trop grosse — un risque annoncé à 0,25 % qui en vaudrait 2,1 %,
sans que rien ne le signale avant le relevé de compte.

Le bot passe donc systématiquement par `order_calc_profit`, qui interroge
le serveur. `diag_xauusd.py` compare les deux et alerte si elles divergent
de plus de 5 %.

## 7.2 Le mode de remplissage a deux échelles différentes

| Mode | Côté symbole (`filling_mode`) | Côté ordre (`type_filling`) |
|---|---|---|
| FOK | 1 | 0 |
| IOC | 2 | 1 |

Confondre les deux donne un rejet 10030 (*Unsupported filling mode*), sans
indice sur la cause. `xau_broker._mode_remplissage` fait la traduction.

## 7.3 Deux points relevés en passant

**`order_check().margin` est la marge totale du compte**, pas celle de
l'ordre soumis. Pour la marge d'un ordre seul, `order_calc_margin`.

**`position.time` est exprimé dans le fuseau du serveur du courtier**,
souvent décalé de deux à trois heures. Comparer cet horodatage à
`time.time()` pour borner la durée d'une position fermerait tout dès
l'ouverture, ou jamais rien. Le bot compare deux horodatages serveur :
celui de la position et celui du dernier tick.

---

# 8. Configuration actuelle

| Paramètre | Valeur | Raison |
|---|---|---|
| `DRY_RUN` | **True** | Aucun ordre tant qu'on ne l'a pas changé |
| `AUTORISER_COMPTE_REEL` | **False** | Verrou dur, indépendant du reste |
| `MULTIPLE_COUT` | 7 | Seuil de rentabilité à 57,1 % |
| `TP_MIN_PCT` | 0,05 % | Plancher si le spread se resserre |
| `RATIO_SL_TP` | 1,0 | Symétrique — l'espérance se lit directement |
| `SPREAD_MAX_USD` | 0,45 | Au-delà, le coût dépasse le TP plancher |
| `RISQUE_PAR_TRADE_PCT` | 0,25 % | Des capitaux propres |
| `LOT_MAX` | 0,10 | Le banc perd par construction |
| `CADENCE_ENTREE_S` | 120 | ~240 trades sur une séance de 8 h |
| `MAX_POSITIONS` | 1 | Coût attribuable sans ambiguïté |
| `PERTE_MAX_JOUR_PCT` | 2 % | Coupe-circuit |
| `TRADES_MAX_JOUR` | 60 | Borne un emballement |
| `HEURE_DEBUT` / `HEURE_FIN` | 9h – 22h | Hors Londres/New York, le spread se creuse |
| `DUREE_MAX_S` | 1800 | Sinon un marché atone bloque le banc |

**Le coupe-circuit ne mesure pas les capitaux propres du compte** mais le
résultat des seules positions portant le numéro magique du bot. Le compte
de test portait 23 positions ouvertes à la main dès le premier essai : un
seuil indexé sur l'equity globale se serait déclenché sur leurs mouvements,
ou serait resté muet pendant que le bot creusait.

---

# 9. Utilisation

```bash
pip install MetaTrader5
```

Ouvrir MetaTrader 5 et s'y connecter à un compte **démo** — le connecteur
Python ne sait pas ouvrir une session à la place de l'utilisateur.

```bash
python diag_xauusd.py
```

Mesure les conditions réelles du courtier. Ne passe aucun ordre.

```bash
python xau_banc.py --duree 300 --cadence 30
```

Séance bornée, utile pour un premier essai. Sans arguments, le banc tourne
jusqu'à Ctrl+C, qui ferme les positions avant de rendre la main.

Pour passer de la simulation aux exécutions réelles sur le compte démo :
mettre `DRY_RUN = False` dans `xau_config.py`, **et activer le bouton
AutoTrading dans MT5** — sans lui, tout ordre est rejeté (code 10027).

---

# 10. Points ouverts

**La ligne de base n'est pas encore mesurée.** Le banc a été validé en
simulation et sa requête d'ordre acceptée par le serveur (`order_check`,
retcode 0), mais aucun ordre n'a été exécuté : le chemin d'envoi réel n'a
pas tourné. C'est la première chose à faire.

**La commission vaut 0 dans la configuration.** MetaQuotes-Demo ne facture
rien ; un compte ECN prélève 6 à 7 USD par lot aller-retour, ce qui déplace
tous les seuils. `COMMISSION_LOT_AR` est à corriger avant de tirer la
moindre conclusion.

**MetaQuotes-Demo n'est pas un vrai courtier.** Flux synthétique,
exécutions parfaites, aucun rejet. Le glissement mesuré sur ce serveur sera
optimiste. Une démo chez un courtier réel donnerait des chiffres
transposables.

**Le signal d'entrée reste à choisir.** La section 4.3 donne le cahier des
charges chiffré : avec les réglages actuels, il faut battre le hasard de
7,1 points de pourcentage. C'est ce que le banc permettra de vérifier, en
comparant n'importe quelle stratégie candidate à sa ligne de base plutôt
qu'à zéro.

**Aucun passage en réel n'est envisagé à ce stade.** `AUTORISER_COMPTE_REEL`
reste à False.

---

# 11. Ce que la mesure réelle a donné

Deux séances sur compte démo, ordres réellement exécutés.

## 11.1 Le banc d'essai — 21 trades, TP = SL = 2,32 USD

| | |
|---|---|
| Réussite | 12/21 = 57,1 % (attendue 45,0 %) |
| Résultat | +55,27 € |
| Spread médian | 0,23 USD |
| Durée médiane | 102 s |

L'écart au taux prévu vaut 1,1 écart-type : du bruit. Sur 21 trades,
rien n'est décidable — il en faudrait environ 400.

## 11.2 Le comparatif — 29 trades, TP = SL = 0,47 USD

C'est la séance qui a tranché la question du TP serré.

| | |
|---|---|
| Réussite | **5/29 = 17,2 %** (attendue 23,5 %) |
| Résultat par trade | **−0,2621 €** |
| Coût théorique par trade | −0,2489 € |
| Cadence | 644 trades/heure |
| Résultat par heure | **−168,89 €** |

Deux enseignements, tous deux nets malgré le petit échantillon :

**Le résultat par trade colle au coût théorique** — −0,2621 mesuré contre
−0,2489 prévu. L'espérance est le coût d'exécution, et rien d'autre.
C'est la vérification directe de la section 4.3 sur des ordres réels.

**Le taux de réussite s'effondre quand la barrière se rapproche.** À
0,47 USD d'objectif pour 0,25 USD de spread, le handicap de départ
représente plus de la moitié de la distance à parcourir. C'est ce qui
produit 17 % de réussite là où une pièce en donnerait 50.

## 11.3 Trois défauts du bot, trouvés par l'exécution seule

Aucun n'était visible en simulation.

**Les durées mélangeaient deux horloges.** `ouvert_le` venait de l'heure
locale, `ferme_le` de l'horodatage serveur : le journal annonçait trois
heures de détention pour des positions vivant 102 secondes.

**Le TP et le SL restaient centrés sur le prix d'avant exécution.** Un
glissement de 1,63 USD a laissé un stop à 0,69 USD au lieu de 2,32. Le
trade a perdu 5,91 € au lieu de 19,88 — bonne surprise cette fois, mais
le même décentrage dans l'autre sens aurait triplé le risque en silence.

**Le motif de sortie était calculé avant le résultat**, donc son dernier
recours comparait un P&L encore nul à zéro. La clôture de fin de séance
était étiquetée « SL » alors qu'elle rapportait +1,03 €.
