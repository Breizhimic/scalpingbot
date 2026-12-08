"""
Configuration du scalper XAUUSD sur MetaTrader 5.

Volontairement separee de config.py, qui pilote le bot actions chez
IBKR : deux courtiers, deux instruments, deux horizons. Les seuls
elements partages sont les notifications ntfy et le fichier .env.

Chaque valeur porte son raisonnement. Les chiffres cites viennent de
diag_xauusd.py execute le 25/08/2026 sur MetaQuotes-Demo, XAUUSD a
4 631 USD : spread median 0,26 a 0,31 USD, amplitude mediane d'une
minute 2,51 USD.
"""

import os
from pathlib import Path

BASE_DIR = Path(__file__).parent


# ==========================================================================
# 1. MODE DE FONCTIONNEMENT
# ==========================================================================

# True  = le bot analyse, calcule et journalise, mais ne passe AUCUN ordre.
#
# Mis a False le 25/08/2026 pour la mesure sur compte demo : le banc d'essai
# a besoin de vraies executions pour mesurer le glissement et l'elargissement
# du spread a l'instant ou le niveau est touche. Ce sont les deux seuls
# chiffres du dossier qu'aucun backtest ne peut donner (RAPPORT.md section 8).
# Remis a True dans la version publiee : un clone ne passe aucun ordre.
#
# Le verrou qui compte reste AUTORISER_COMPTE_REEL juste en dessous :
# tant qu'il vaut False, le bot refuse de demarrer sur un compte reel.
DRY_RUN = True

# Verrou dur. Tant qu'il vaut False, le bot refuse de demarrer si le
# terminal est connecte a un compte reel, quel que soit le reste de la
# configuration. Le mettre a True est une decision separee et explicite.
AUTORISER_COMPTE_REEL = False


# ==========================================================================
# 2. SYMBOLE
# ==========================================================================

# None = detection automatique. Les courtiers suffixent l'or de facon
# non normalisee (.m pour micro, .raw pour ECN...) ; le broker balaie
# les noms connus puis le catalogue.
SYMBOLE = None

# Terminal MetaTrader a piloter. mt5.initialize() lance le terminal s'il
# est ferme, mais choisit le premier venu : avec plusieurs installations
# - MetaQuotes et Pepperstone cohabitent sur la machine de developpement -
# il faut designer laquelle, sinon le bot se connecte au mauvais compte
# sans rien dire.
#
# Le terminal doit avoir enregistre le mot de passe du compte pour se
# connecter seul. Sinon il s'ouvre sur la fenetre de connexion et le bot
# attend une session qui ne viendra jamais.

# Chemin impose. Le laisser a None fait chercher automatiquement, ce qui
# permet au meme depot de tourner sur une autre machine sans retouche.
CHEMIN_MT5_IMPOSE = None


def _chercher_terminal() -> str | None:
    """
    Retrouve terminal64.exe, en preferant Pepperstone.

    Cherche d'abord dans les emplacements d'installation habituels, puis
    dans le registre des terminaux que MetaQuotes tient sous AppData :
    chaque instance y depose un origin.txt qui pointe vers son dossier
    d'installation. Cette seconde piste retrouve aussi les installations
    portables ou hors Program Files.
    """
    programmes = [Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
                  Path(os.environ.get("ProgramFiles(x86)",
                                      r"C:\Program Files (x86)"))]
    candidats = []
    for base in programmes:
        if not base.is_dir():
            continue
        try:
            for dossier in base.iterdir():
                exe = dossier / "terminal64.exe"
                if exe.is_file():
                    candidats.append(exe)
        except OSError:
            pass

    # Le registre des instances : AppData/Roaming/MetaQuotes/Terminal/*/origin.txt
    racine = Path(os.environ.get("APPDATA", "")) / "MetaQuotes" / "Terminal"
    if racine.is_dir():
        for instance in racine.iterdir():
            origine = instance / "origin.txt"
            if not origine.is_file():
                continue
            try:
                brut = origine.read_bytes()
                # origin.txt est en UTF-16 avec marque d'ordre
                texte = brut.decode("utf-16" if brut[:2] in (b"\xff\xfe", b"\xfe\xff")
                                    else "utf-8-sig", errors="ignore").strip()
            except OSError:
                continue
            exe = Path(texte) / "terminal64.exe"
            if exe.is_file() and exe not in candidats:
                candidats.append(exe)

    if not candidats:
        return None
    # Pepperstone d'abord : c'est le compte sur lequel le bot travaille.
    for exe in candidats:
        if "pepperstone" in str(exe).lower():
            return str(exe)
    return str(candidats[0])


CHEMIN_MT5 = CHEMIN_MT5_IMPOSE or _chercher_terminal()

# Identifiant appose a chaque ordre. Permet au bot de reconnaitre ses
# propres positions et d'ignorer celles ouvertes a la main dans MT5.
MAGIC = 20260825


# ==========================================================================
# 3. TAKE PROFIT ET STOP LOSS — plancher au cout reel
# ==========================================================================
#
# Le point central du dossier. L'objectif initial de 0,01 % vaut 0,46 USD
# a 4 631 USD l'once, pour un spread median de 0,26 USD :
#
#     trade gagnant   +0,46 - 0,26 = +0,20 USD
#     trade perdant   -0,46 - 0,26 = -0,72 USD
#     -> il faudrait gagner 78 % des trades pour finir a l'equilibre
#
# Avec un TP et un SL symetriques poses a 0,46 USD alors que le marche
# parcourt 2,51 USD par minute, lequel se declenche ne depend pas de la
# direction du marche mais du chemin emprunte : environ 50 %. L'ecart
# entre 78 % requis et 50 % atteignable est la perte structurelle.
#
# Le bot ne fixe donc pas le TP en pourcentage du prix, mais en multiple
# du cout aller-retour mesure a l'instant de l'entree.

# TP = SL = ce multiple x (spread mesure + commission).
#
# Poser TP = SL = k x cout donne un gain net de cout x (k-1) et une perte
# nette de cout x (k+1). Le seuil de rentabilite se simplifie alors :
#
#     reussite minimale = (k + 1) / 2k
#
# Le cout disparait de l'expression. C'est precisement ce qui justifie
# d'exprimer l'objectif en multiple du cout plutot qu'en pourcentage du
# prix : le seuil a atteindre ne bouge plus quand le spread s'elargit,
# alors qu'un TP fixe en pourcentage le voit grimper a chaque a-coup.
#
#     k =  2   ->  75,0 %      k =  7   ->  57,1 %
#     k =  3   ->  66,7 %      k = 10   ->  55,0 %
#     k =  5   ->  60,0 %      k = 15   ->  53,3 %
#
# Retenu : 7. En dessous, le seuil reste au-dessus de 60 %, ce qu'aucun
# signal ne tient durablement. Au-dessus, la position dure trop pour
# meriter encore le nom de scalping, et le swap entre dans le calcul.
# A 7, l'objectif vaut 2,38 USD pour un spread de 0,34 : sensiblement
# le plancher de 0,05 % ci-dessous, les deux bornes concordent.
MULTIPLE_COUT = 7.0

# Plancher et plafond absolus, en pourcentage du prix. Le plancher
# protege des instants ou le spread se resserre anormalement ; le
# plafond evite qu'un elargissement transforme le scalp en swing.
TP_MIN_PCT = 0.0005      # 0,05 %  = 2,32 USD a 4 631
TP_MAX_PCT = 0.0030      # 0,30 %  = 13,9 USD

# Rapport SL / TP. A 1,0, les deux sont symetriques : c'est la demande
# initiale, et c'est aussi le seul reglage dont l'esperance se lit
# directement. Au-dessus de 1, on achete un taux de reussite flatteur
# en echange de pertes plus lourdes — le piege documente en section 5
# de PROJET_XAUUSD.md.
RATIO_SL_TP = 1.0

# Au-dela de ce spread, le bot n'ouvre pas. A 0,45 USD, le cout depasse
# le TP plancher : ouvrir reviendrait a payer pour entrer.
SPREAD_MAX_USD = 0.45

# Nombre de ticks retenus pour la mediane glissante du spread. Un seul
# releve est trop bruite : le spread de l'or oscille d'un tick a l'autre.
SPREAD_ECHANTILLON = 40

# Commission aller-retour, en USD par lot. MT5 ne l'expose pas avant
# execution. MetaQuotes-Demo ne facture rien ; un compte ECN preleve
# 6 a 7 USD. A corriger avant toute conclusion tiree du banc d'essai.
COMMISSION_LOT_AR = 0.0


# ==========================================================================
# 4. TAILLE DU LOT — risque fractionnaire
# ==========================================================================
#
# La taille suit les capitaux propres : elle monte quand le compte monte,
# descend quand il descend. C'est la demande initiale, et c'est aussi ce
# qui empeche une serie de pertes de se transformer en ruine, puisque
# chaque perte reduit la mise suivante.
#
#     lot = (capitaux propres x RISQUE_PAR_TRADE_PCT) / (distance SL x valeur du point)
#
# La valeur du point est demandee au serveur (order_calc_profit) et non
# deduite de trade_tick_value : sur MetaQuotes-Demo ce champ annonce 0,10
# la ou le serveur calcule 85,69 EUR par mouvement de 1 USD sur un lot,
# soit un facteur 8,6. Un lot calcule dessus serait huit fois trop gros.

RISQUE_PAR_TRADE_PCT = 0.0025      # 0,25 % des capitaux propres

# Plafond absolu. Le banc d'essai perd de l'argent par construction —
# il mesure la derive de cout. Inutile de le laisser grossir.
LOT_MAX = 0.10

# Si le lot calcule tombe sous le minimum du courtier (0,01), respecter
# le lot minimum ferait depasser le budget de risque. True = on renonce
# au trade plutot que de depasser.
REFUSER_SI_RISQUE_DEPASSE = True


# ==========================================================================
# 5. LE BANC D'ESSAI
# ==========================================================================
#
# Aucun signal directionnel : les entrees sont tirees a pile ou face.
#
# L'objet n'est pas de gagner mais d'etablir la ligne de base. Un banc
# a entrees aleatoires perd exactement le cout d'execution — spread,
# commission, glissement, swap. Ce chiffre est ce que toute strategie
# devra battre avant de pouvoir se dire rentable. Sans lui, un signal
# qui perd 3 % par mois est indiscernable d'un signal correct paye trop
# cher.
#
# C'est la demarche du reste du depot : section 4 de PROJET.md, ou
# chaque seuil vient d'une mesure et non d'une intuition.

BANC_ACTIF = True

# Secondes entre deux tentatives d'ouverture. A 120 s, une seance de
# 8 h produit ~240 trades : assez pour que la mediane du cout se
# stabilise, assez peu pour ne pas saturer le journal.
CADENCE_ENTREE_S = 120

# Graine du tirage. Une valeur fixe rend la seance reproductible ;
# None tire au hasard.
GRAINE_ALEATOIRE = None

# Positions simultanees. A 1, chaque trade est isole : son cout est
# attribuable sans ambiguite.
MAX_POSITIONS = 1

# Duree maximale d'une position, en secondes. Ni le TP ni le SL n'ont
# ete touches : le trade est clos et marque "expire". Sans cette borne,
# une position ouverte dans un marche atone bloque le banc.
DUREE_MAX_S = 1800


# ==========================================================================
# 6. GARDE-FOUS
# ==========================================================================

# Coupe-circuit journalier, en part des capitaux propres au debut de la
# seance. Atteint, le bot ferme tout et s'arrete jusqu'au lendemain.
PERTE_MAX_JOUR_PCT = 0.02

# Quota d'ordres. Borne le cout d'un emballement : boucle qui reouvre
# aussitot apres chaque cloture, flux de cotations erratique qui
# declenche TP et SL en rafale. A 60, une journee coute au pire
# 60 x le cout d'un aller-retour.
TRADES_MAX_JOUR = 60

# Plage horaire (heure locale de la machine). L'or se traite presque
# 24 h sur 24, mais le spread se creuse hors des seances de Londres et
# New York : mesurer le cout d'execution pendant ces creux fausserait
# la ligne de base vers le haut.
HEURE_DEBUT = 9
HEURE_FIN = 22

# Fermer toute position avant le swap de 23 h. Sur l'or il est lourd et
# asymetrique (-12,6 en long contre -4,6 en short sur ce compte) : le
# laisser courir melangerait un cout de portage a la mesure du cout
# d'execution.
FERMER_AVANT_SWAP = True
HEURE_SWAP = 22

# Glissement tolere a l'entree, en points. Au-dela, l'ordre est rejete
# par le serveur plutot qu'execute a un prix degrade.
DEVIATION_POINTS = 20


# ==========================================================================
# 7. JOURNAL
# ==========================================================================

# Les journaux s'ecrivent en continu : le suivi d'equity toutes les cinq
# secondes, le journal des trades a chaque cloture. Dans un dossier
# synchronise par OneDrive, cela declenche un envoi permanent et expose
# a des verrous de fichier au pire moment.
#
# La variable d'environnement SCALPINGBOT_LOGS deplace le dossier hors
# de la synchronisation, par exemple :
#     setx SCALPINGBOT_LOGS C:\ScalpingBot-logs
DOSSIER_LOGS = Path(os.environ.get("SCALPINGBOT_LOGS") or (BASE_DIR / "logs"))
FICHIER_TRADES = DOSSIER_LOGS / "xau_trades.csv"
FICHIER_JOURNAL = DOSSIER_LOGS / "xau_bot.log"

# Intervalle du recapitulatif imprime en console, en secondes.
INTERVALLE_BILAN_S = 300


# ==========================================================================
# Fonctions derivees
# ==========================================================================

def cout_aller_retour(spread_usd: float, taille_contrat: float = 100.0) -> float:
    """
    Cout complet d'un aller-retour, exprime en USD par once.

    Le spread est deja dans cette unite. La commission est un montant
    par lot : la ramener a l'once la rend comparable au spread et a
    l'objectif de gain.
    """
    commission = COMMISSION_LOT_AR / taille_contrat if taille_contrat else 0.0
    return spread_usd + commission


def distances(prix: float, spread_usd: float,
              taille_contrat: float = 100.0) -> tuple[float, float]:
    """
    Distances du take profit et du stop loss, en USD.

    Le TP vaut MULTIPLE_COUT fois le cout aller-retour, borne par
    TP_MIN_PCT et TP_MAX_PCT. Le SL en decoule par RATIO_SL_TP.
    """
    cout = cout_aller_retour(spread_usd, taille_contrat)
    tp = cout * MULTIPLE_COUT
    tp = max(tp, prix * TP_MIN_PCT)
    tp = min(tp, prix * TP_MAX_PCT)
    return tp, tp * RATIO_SL_TP


def reussite_minimale(tp: float, sl: float, cout: float) -> float | None:
    """
    Part de trades gagnants necessaire pour finir a l'equilibre.

    Le cout est paye dans les deux cas : il ampute le gain et aggrave
    la perte. Renvoie None quand le gain net est negatif, c'est-a-dire
    quand aucun taux de reussite ne suffit.
    """
    gain = tp - cout
    perte = sl + cout
    if gain <= 0:
        return None
    return perte / (gain + perte)
