"""
Achat seul, take profit tres court, aucun stop loss.

    python xau_achat_seul.py --duree 3600
    python xau_achat_seul.py --analyse          (relit le journal, ne trade pas)

Teste une strategie demandee le 26/08/2026 : n'acheter jamais que a la
hausse, sortir sur un gain minuscule, et ne jamais couper une perte.

# Ce que cette structure est vraiment

Elle n'est pas ce qu'elle parait, dans les deux sens.

Sans stop, chaque trade finit gagnant : sur une marche aleatoire le
prix revient toucher le take profit avec probabilite 1. L'esperance par
trade vaut donc +TP - spread, soit un nombre POSITIF. Ce n'est pas une
strategie perdante trade par trade, et c'est ce qui la rend seduisante.

Le prix a payer est ailleurs, et il ne se lit pas dans le releve des
trades :

  - le temps d'attente moyen d'une marche aleatoire sans borne basse
    est INFINI ; une position peut rester ouverte des semaines
  - la perte flottante pendant l'attente n'est bornee par rien
  - les positions s'accumulent, chacune immobilisant de la marge
  - le compte ne meurt pas de trades perdants mais d'un appel de marge,
    avec 100 % de reussite affichee jusqu'au bout

# Comment ce script empeche l'illusion

Le releve des trades realises va montrer un sans-faute. C'est mecanique
et ca ne veut rien dire. Le script mesure donc en priorite :

  - l'EQUITY, seul chiffre honnete, qui inclut le flottant
  - la perte flottante maximale atteinte
  - le nombre de positions ouvertes simultanement
  - le niveau de marge, et sa distance au stop out
  - l'age des positions qui n'ont jamais atteint leur cible

A la fin de seance tout est solde, y compris ce qui est en perte : sans
cela le bilan cacherait precisement ce qu'on cherche a mesurer.

# Garde-fous

Le nombre de positions est plafonne et l'ouverture s'arrete quand le
niveau de marge descend trop bas. Sans ces bornes, le test se terminerait
par un appel de marge au lieu d'une mesure.
"""

import argparse
import csv
import logging
import signal
import statistics
import sys
import time
from datetime import datetime

import MetaTrader5 as mt5

import xau_config as cfg
from xau_broker import BrokerMT5, ErreurBroker

log = logging.getLogger("xau.achat")

FICHIER = cfg.DOSSIER_LOGS / "xau_achat_seul.csv"
SUIVI = cfg.DOSSIER_LOGS / "xau_achat_seul_equity.csv"

MAGIC = 20260901

# Objectif en USD. A 4 594 l'once, 0,30 represente 0,0065 % du prix.
TP_USD = 0.30

LOT = 0.01

# Delai maximal entre deux achats. Le bot n'attend pas ce delai si une
# position vient de se fermer : il rouvre aussitot. La cadence est donc
# "a la fermeture d'une position, ou au bout de CADENCE_S, le premier
# des deux".
#
# En marche montant les positions se soldent vite et c'est la fermeture
# qui commande le rythme. En marche baissant plus rien ne se ferme, et
# le delai prend le relais : le carnet se remplit alors en
# CADENCE_S x MAX_POSITIONS secondes, soit un peu moins de sept minutes
# aux valeurs par defaut.
CADENCE_S = 10

# Plafond de positions simultanees. A 0,01 lot et 1:30, chacune
# immobilise ~196 EUR : 40 positions font 16 % d'un compte de 50 000.
# Sans ce plafond l'experience finit en appel de marge au lieu de
# produire une mesure.
MAX_POSITIONS = 40

# ---------------------------------------------------------------------
# Levier 1 : espacer les entrees par le prix, pas par le temps
# ---------------------------------------------------------------------
#
# La seance du 26/08 a montre le defaut. En achetant toutes les dix
# secondes sans regarder le prix, le bot a empile ses 40 positions dans
# une bande de 5 USD (4596,80 a 4601,88). Elles avaient donc toutes
# besoin exactement du meme rebond pour se solder, et le carnet est
# reste sature 49 % du temps - dans un marche qui montait.
#
# Avec cette regle, on n'achete que sous la plus basse position deja
# ouverte, moins cet ecart. Le carnet devient une echelle descendante :
# la position la plus haute se solde au premier rebond, puis la
# suivante, au lieu de tout attendre ensemble.
ECART_USD = 0.50

# ---------------------------------------------------------------------
# Levier 2 : plafonner la perte du panier, pas celle de chaque trade
# ---------------------------------------------------------------------
#
# Sans stop, le risque n'est pas par position : il est dans le flottant
# agrege. Un stop par trade serait d'ailleurs contre-productif ici,
# puisqu'il ramenerait l'esperance a moins le spread - exactement ce que
# 5 422 trades ont deja mesure.
#
# Deux seuils, en part des capitaux propres du depart :
#   - au premier, on cesse d'ouvrir et on laisse le carnet respirer
#   - au second, on solde tout
PANIER_PAUSE_PCT = 0.005      # 0,5 %  ~ 245 EUR sur 49 000
PANIER_STOP_PCT = 0.020       # 2,0 %  ~ 980 EUR

# Part du seuil de pause a laquelle on reprend les achats. Sans cette
# hysteresis, la seance du 28/08 a bascule 232 fois entre pause et
# reprise : chaque reprise autorisait un achat qui repassait aussitot
# sous le seuil. Le garde-fou ne retenait donc presque rien.
SORTIE_PAUSE = 0.60

# Repos apres un stop panier, en secondes.
#
# Le 28/08, le stop a solde 17 positions a 17h56 pour -986 EUR. Le bot a
# aussitot recommence a construire son echelle dans le meme marche en
# chute, et a repris -772 EUR de plus en une heure. Le stop bornait les
# positions, pas la strategie.
#
# Une heure de repos aurait divise la perte de la seance par deux.
REPOS_APRES_STOP_S = 3600

# Au-dela de ce nombre de stops, la seance s'arrete. Deux stops dans la
# journee signifient que le marche tend franchement contre la strategie :
# insister n'est plus une mesure, c'est de l'acharnement.
STOPS_MAX_SEANCE = 2

# ---------------------------------------------------------------------
# Mode continu : porter la nuit, jamais le week-end
# ---------------------------------------------------------------------
#
# Sur trois seances de 10 h, 1 189 EUR de pertes sur 1 393 - soit 85 % -
# venaient de la cloture forcee de fin de seance, a un instant
# arbitraire. Or 98,2 % des achats ressortent en moins d'un jour et
# 99,7 % en moins de 29, quand le point mort du swap est justement a
# 29 nuits : porter bat realiser dans la quasi-totalite des cas.
#
# Le week-end, lui, ne se porte pas. Marche ferme, aucun stop ne peut
# s'executer, et l'ouverture du lundi decale d'au moins 10 USD un
# week-end sur douze. Le pire ecart observe sur 247 week-ends vaut
# -103 USD, soit -1 770 EUR sur un carnet de vingt positions - bien
# au-dela du stop panier, et impossible a defendre.
#
# Le bot solde donc tout le vendredi soir et s'arrete, quoi qu'il
# arrive. Heure locale.
FERMETURE_VENDREDI = (22, 45)

# On cesse d'ouvrir sous ce niveau de marge. Le stop out du courtier
# est a 50 % : s'en approcher ferait liquider par le broker, ce qui
# detruirait la mesure en plus du compte.
MARGE_MIN_PCT = 400.0

# Coupe-circuit sur l'equity, flottant compris. C'est le seul seuil qui
# a un sens ici : le realise ne baissera jamais.
PERTE_MAX_PCT = 0.10


# ==========================================================================

def fin_de_semaine() -> tuple[bool, str]:
    """
    Dit s'il faut solder et s'arreter, et pourquoi.

    Le week-end est le seul moment ou le carnet ne peut pas etre
    defendu : marche ferme, stop panier inoperant, et une ouverture du
    lundi qui a deja decale de 103 USD dans l'historique.
    """
    m = datetime.now()
    if m.weekday() == 4 and (m.hour, m.minute) >= FERMETURE_VENDREDI:
        return True, "vendredi soir, fermeture avant le week-end"
    if m.weekday() >= 5:
        return True, "week-end, le marche est ferme"
    return False, ""


class AchatSeul:

    def __init__(self, tp_usd: float, cadence: float = CADENCE_S,
                 max_positions: int = MAX_POSITIONS,
                 ecart: float = ECART_USD):
        self.tp_usd = tp_usd
        self.cadence = cadence
        self.max_positions = max_positions
        self.ecart = ecart
        self.pause_panier = 0.0     # fixes au demarrage, sur l'equity
        self.stop_panier = 0.0
        self.en_pause = False
        self.repos_jusqu_a = 0.0    # arme par un stop panier
        self.stops = 0
        self.broker = BrokerMT5(magic=MAGIC, archiver_auto=False)
        self.clos = []
        self.derniere_entree = 0.0
        # Arme par une cloture : autorise la reouverture immediate, sans
        # attendre la cadence. Consomme des qu'un achat part.
        self.rouvrir_aussitot = False
        self.equity_debut = 0.0
        self.pire_flottant = 0.0
        self.pic_positions = 0
        self.pire_marge = float("inf")

    # ------------------------------------------------------------------

    def ouvrir(self, spread: float, contrat: float):
        cout = cfg.cout_aller_retour(spread, contrat)
        # Distance de stop passee a 0 : le broker n'en posera aucun.
        trade = self.broker.ouvrir("LONG", LOT, self.tp_usd, 0.0, spread, cout)
        self.derniere_entree = time.time()
        self.rouvrir_aussitot = False
        return trade

    def est_lheure(self) -> bool:
        """
        Le rythme voulu : rouvrir des qu'une position se ferme, sans
        attendre, et sinon au bout de la cadence.

        Un seul achat par passage, meme si plusieurs positions se sont
        fermees en meme temps : les empiler au meme instant et au meme
        prix ne ferait qu'une position plus grosse, pas une mesure plus
        riche.
        """
        return (self.rouvrir_aussitot
                or time.time() - self.derniere_entree >= self.cadence)

    def plancher(self, positions) -> float | None:
        """Prix au-dessous duquel le prochain achat est autorise."""
        if not positions:
            return None                 # carnet vide : on achete ou on est
        return min(p.price_open for p in positions) - self.ecart

    def obstacle(self, spread, compte, prix, flottant) -> str | None:
        """Renvoie la raison de ne pas ouvrir, ou None si la voie est libre."""
        positions = self.broker.positions()

        if len(positions) >= self.max_positions:
            return f"plafond de {self.max_positions} positions atteint"

        if time.time() < self.repos_jusqu_a:
            reste = (self.repos_jusqu_a - time.time()) / 60
            return f"repos apres stop panier, encore {reste:.0f} min"

        # Levier 2 : le flottant agrege commande, pas chaque position.
        # L'hysteresis evite le battement autour du seuil : une fois en
        # pause, il faut remonter nettement au-dessus pour reprendre.
        seuil = (self.pause_panier * SORTIE_PAUSE if self.en_pause
                 else self.pause_panier)
        if flottant <= -seuil:
            return (f"flottant a {flottant:.2f} EUR, sous le seuil de "
                    f"{'reprise' if self.en_pause else 'pause'} "
                    f"({-seuil:.2f})")

        if spread is None:
            return "spread pas encore mesure"
        if spread > cfg.SPREAD_MAX_USD:
            return f"spread trop large ({spread:.2f} USD)"

        niveau = compte.margin_level if compte.margin else float("inf")
        if niveau < MARGE_MIN_PCT:
            return f"niveau de marge tombe a {niveau:.0f} %"

        # Levier 1 : n'acheter que sous la plus basse position ouverte.
        seuil = self.plancher(positions)
        if seuil is not None and prix > seuil:
            return (f"prix {prix:.2f} au-dessus du plancher {seuil:.2f} "
                    f"(plus basse entree - {self.ecart:.2f})")

        return None

    def observer(self, compte):
        """Retient les extremes, qui sont le vrai resultat de ce test."""
        positions = self.broker.positions()
        flottant = sum(p.profit + p.swap for p in positions)
        self.pire_flottant = min(self.pire_flottant, flottant)
        self.pic_positions = max(self.pic_positions, len(positions))
        if compte.margin:
            self.pire_marge = min(self.pire_marge, compte.margin_level)
        return positions, flottant

    def recolter(self):
        neufs = self.broker.recolter_fermees()
        self.clos.extend(neufs)
        for t in neufs:
            archiver(t)
        return neufs


def archiver(t):
    cfg.DOSSIER_LOGS.mkdir(parents=True, exist_ok=True)
    neuf = not FICHIER.exists()
    with FICHIER.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";")
        if neuf:
            w.writerow(["horodatage", "prix_entree", "prix_sortie", "tp",
                        "spread_entree", "duree_s", "pnl", "swap", "motif"])
        # Heure locale, comme le suivi d'equity. La version precedente
        # datait les trades sur ferme_le, qui vient de l'horloge du
        # serveur : les deux journaux etaient decales de trois heures et
        # ne se recoupaient plus. La duree, elle, reste calculee entre
        # deux horodatages serveur - c'est le seul endroit ou ils sont
        # comparables.
        w.writerow([
            datetime.now().isoformat(timespec="seconds"),
            f"{t.prix_entree:.2f}", f"{t.prix_sortie:.2f}", f"{t.tp:.2f}",
            f"{t.spread_entree:.3f}", f"{t.duree_s:.0f}",
            f"{t.pnl:.2f}", f"{t.swap:.2f}", t.motif])


def suivre(compte, positions, flottant):
    """Trace l'equity seconde par seconde : la courbe qui ne ment pas."""
    neuf = not SUIVI.exists()
    with SUIVI.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";")
        if neuf:
            w.writerow(["horodatage", "equity", "solde", "positions",
                        "flottant", "marge", "niveau_marge"])
        w.writerow([datetime.now().isoformat(timespec="seconds"),
                    f"{compte.equity:.2f}", f"{compte.balance:.2f}",
                    len(positions), f"{flottant:.2f}",
                    f"{compte.margin:.2f}",
                    f"{compte.margin_level:.0f}" if compte.margin else ""])


# ==========================================================================

def analyser(depuis: datetime = None):
    """
    `depuis` ecarte les seances precedentes. Le journal s'accumule d'un
    lancement a l'autre, et melanger une seance perdante avec une
    gagnante donne un chiffre qui ne decrit ni l'une ni l'autre.
    """
    if not FICHIER.exists():
        print(f"  Aucun journal a {FICHIER}.")
        return
    L = list(csv.DictReader(FICHIER.open(encoding="utf-8"), delimiter=";"))
    if depuis:
        L = [x for x in L
             if datetime.fromisoformat(x["horodatage"]) >= depuis]
    if not L:
        print("  Journal vide, ou aucun trade sur la periode demandee.")
        return

    pnl = [float(x["pnl"]) for x in L]
    duree = [float(x["duree_s"]) for x in L]
    gagnants = sum(1 for p in pnl if p > 0)
    motifs = {}
    for x in L:
        motifs[x["motif"]] = motifs.get(x["motif"], 0) + 1

    print()
    print("=" * 74)
    print(f"  ACHAT SEUL, TP COURT, SANS STOP - {len(L)} trades")
    print("=" * 74)

    print("\n  CE QUE LE RELEVE DES TRADES RACONTE")
    print(f"    Trades clos           {len(L)}")
    print(f"    Reussite              {gagnants}/{len(L)} = {gagnants/len(L):.1%}")
    print(f"    Resultat realise      {sum(pnl):+.2f} EUR")
    print(f"    Duree mediane         {statistics.median(duree):.0f} s"
          f"   maximum {max(duree):.0f} s")
    print(f"    Motifs de sortie      {motifs}")

    print("\n  Ce releve est mecaniquement flatteur : sans stop, une position")
    print("  ne se ferme que lorsqu'elle gagne. Les pertes ne sont pas")
    print("  absentes, elles sont encore ouvertes. Le seul chiffre qui")
    print("  compte est l'equity, ci-dessous.")

    if SUIVI.exists():
        S = list(csv.DictReader(SUIVI.open(encoding="utf-8"), delimiter=";"))
        if depuis:
            S = [x for x in S
                 if datetime.fromisoformat(x["horodatage"]) >= depuis]
        if S:
            eq = [float(x["equity"]) for x in S]
            fl = [float(x["flottant"]) for x in S]
            pos = [int(x["positions"]) for x in S]
            niv = [float(x["niveau_marge"]) for x in S if x["niveau_marge"]]
            print("\n  CE QUE L'EQUITY RACONTE")
            print(f"    Equity au depart      {eq[0]:,.2f} EUR")
            print(f"    Equity a la fin       {eq[-1]:,.2f} EUR")
            print(f"    VARIATION REELLE      {eq[-1]-eq[0]:+,.2f} EUR"
                  f"   ({(eq[-1]/eq[0]-1)*100:+.2f} %)")
            print(f"    Plus bas atteint      {min(eq):,.2f} EUR"
                  f"   ({(min(eq)/eq[0]-1)*100:+.2f} %)")
            print(f"    Pire perte flottante  {min(fl):+,.2f} EUR")
            print(f"    Positions simultanees {max(pos)} au maximum")
            if niv:
                print(f"    Niveau de marge le plus bas  {min(niv):,.0f} %"
                      f"   (stop out du courtier a 50 %)")

            ecart = sum(pnl) - (eq[-1] - eq[0])
            print(f"\n    Realise annonce       {sum(pnl):+,.2f} EUR")
            print(f"    Gagne reellement      {eq[-1]-eq[0]:+,.2f} EUR")
            print(f"    ECART                 {ecart:+,.2f} EUR"
                  f"  <- ce que le releve cachait")
    print("=" * 74)


# ==========================================================================

_arret = False


def _stop(signum, frame):
    global _arret
    _arret = True
    print()
    log.info("Arret demande. Solde de TOUTES les positions, y compris "
             "celles en perte - sans quoi le bilan cacherait l'essentiel.")


def main():
    a = argparse.ArgumentParser(description="Achat seul, TP court, sans stop.")
    a.add_argument("--duree", type=float, default=0,
                   help="secondes de seance ; 0 = jusqu'a Ctrl+C")
    a.add_argument("--tp", type=float, default=TP_USD,
                   help=f"objectif en USD (defaut {TP_USD})")
    a.add_argument("--cadence", type=float, default=CADENCE_S,
                   help=f"delai maximal entre deux achats, en secondes "
                        f"(defaut {CADENCE_S}). Une cloture rouvre aussitot, "
                        f"sans attendre ce delai.")
    a.add_argument("--max-positions", type=int, default=MAX_POSITIONS,
                   dest="max_positions",
                   help=f"plafond de positions simultanees (defaut "
                        f"{MAX_POSITIONS})")
    a.add_argument("--ecart", type=float, default=ECART_USD,
                   help=f"USD minimum sous la plus basse position ouverte "
                        f"avant de racheter (defaut {ECART_USD}). 0 revient "
                        f"a l'ancien comportement, aveugle au prix.")
    a.add_argument("--pause-panier", type=float, default=None,
                   dest="pause_panier", metavar="EUR",
                   help=f"flottant a partir duquel on cesse d'ouvrir "
                        f"(defaut {PANIER_PAUSE_PCT*100:.1f} %% des capitaux)")
    a.add_argument("--stop-panier", type=float, default=None,
                   dest="stop_panier", metavar="EUR",
                   help=f"flottant a partir duquel on solde tout "
                        f"(defaut {PANIER_STOP_PCT*100:.1f} %% des capitaux)")
    a.add_argument("--analyse", action="store_true",
                   help="relit le journal et s'arrete")
    a.add_argument("--repos", type=float, default=REPOS_APRES_STOP_S,
                   metavar="SECONDES",
                   help=f"repos apres un stop panier avant de reconstruire "
                        f"(defaut {REPOS_APRES_STOP_S:.0f} s)")
    a.add_argument("--stops-max", type=int, default=STOPS_MAX_SEANCE,
                   dest="stops_max",
                   help=f"nombre de stops panier apres lequel la seance "
                        f"s'arrete (defaut {STOPS_MAX_SEANCE})")
    a.add_argument("--garder", action="store_true",
                   help="ne pas solder les positions en quittant : elles "
                        "seront reprises au prochain lancement. Sans effet "
                        "le vendredi soir, ou tout est solde quoi qu'il "
                        "arrive.")
    a.add_argument("--depuis", metavar="AAAA-MM-JJTHH:MM",
                   help="n'analyser que les trades posterieurs a cette date, "
                        "pour isoler une seance")
    args = a.parse_args()

    if args.analyse:
        analyser(datetime.fromisoformat(args.depuis) if args.depuis else None)
        return 0

    cfg.DOSSIER_LOGS.mkdir(parents=True, exist_ok=True)
    forme = logging.Formatter("%(asctime)s  %(levelname)-7s %(message)s",
                              datefmt="%H:%M:%S")
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(forme)
    fich = logging.FileHandler(cfg.DOSSIER_LOGS / "xau_achat_seul.log",
                               encoding="utf-8")
    fich.setFormatter(forme)
    racine = logging.getLogger()
    racine.setLevel(logging.INFO)
    racine.handlers = [console, fich]

    signal.signal(signal.SIGINT, _stop)

    log.info("=" * 68)
    log.info("ACHAT SEUL - TP %.2f USD, AUCUN STOP LOSS", args.tp)
    log.info("=" * 68)

    bot = AchatSeul(args.tp, args.cadence, args.max_positions,
                    args.ecart)
    try:
        compte = bot.broker.connexion()
    except ErreurBroker as e:
        log.error("%s", e)
        return 1

    if cfg.DRY_RUN:
        log.warning("DRY_RUN actif : aucun ordre, donc aucune mesure.")

    bot.equity_debut = compte.equity
    bot.pause_panier = (args.pause_panier if args.pause_panier is not None
                        else compte.equity * PANIER_PAUSE_PCT)
    bot.stop_panier = (args.stop_panier if args.stop_panier is not None
                       else compte.equity * PANIER_STOP_PCT)
    marge_unitaire = mt5.order_calc_margin(
        mt5.ORDER_TYPE_BUY, bot.broker.symbole, LOT,
        bot.broker.tick().ask) or 0.0
    log.info("Lot %g, TP %.2f USD, aucun stop", LOT, args.tp)
    log.info("Rythme : reouverture immediate a chaque cloture, sinon au "
             "bout de %.0f s", args.cadence)
    if args.ecart > 0:
        log.info("Espacement : rachat seulement sous la plus basse position "
                 "ouverte moins %.2f USD", args.ecart)
    else:
        log.warning("Espacement desactive : le bot rachetera aveuglement au "
                    "prix du moment, comme lors de la seance du 26/08.")
    log.info("Panier : pause du flottant a -%.2f EUR, reprise a -%.2f, "
             "cloture totale a -%.2f EUR", bot.pause_panier,
             bot.pause_panier * SORTIE_PAUSE, bot.stop_panier)
    log.info("Apres un stop panier : %.0f min de repos, arret de la seance "
             "au %d-eme stop", args.repos / 60, args.stops_max)
    log.info("Plafond %d positions, soit %.0f s pour saturer le carnet "
             "si rien ne se ferme", args.max_positions,
             args.cadence * args.max_positions)
    log.info("Marge par position %.2f EUR, soit %.2f EUR au plafond "
             "(%.1f %% du compte)", marge_unitaire,
             marge_unitaire * args.max_positions,
             marge_unitaire * args.max_positions / compte.equity * 100)
    gain = args.tp * LOT * 100 * 0.857
    perte = 1.0 * LOT * 100 * 0.857 * args.max_positions
    log.warning("Un TP touche rapporte %.3f EUR. Une baisse de 1 USD sur "
                "un carnet plein en coute %.2f, soit %.0f gains.",
                gain, perte, perte / gain if gain else 0)
    log.warning("Sans stop, le releve des trades affichera 100 %% de "
                "reussite quoi qu'il arrive. Suivre l'equity, pas le realise.")

    debut_seance = datetime.now()
    fermeture_forcee = False
    echeance = time.time() + args.duree if args.duree else None
    dernier_bilan = time.time()
    dernier_suivi = 0.0
    dernier_obstacle = None

    try:
        while not _arret:
            if echeance and time.time() >= echeance:
                log.info("Duree de seance atteinte.")
                break

            stop_hebdo, raison = fin_de_semaine()
            if stop_hebdo:
                log.warning("FIN DE SEMAINE : %s. Cloture de tout.", raison)
                fermeture_forcee = True
                break

            spread = bot.broker.releve_spread()
            t = bot.broker.tick()
            compte = bot.broker.compte()
            if not compte or not t:
                time.sleep(0.5)
                continue

            fermes = bot.recolter()
            for tr in fermes:
                log.info("Clos +%.2f EUR apres %.0f s (%s)",
                         tr.pnl, tr.duree_s, tr.motif)
            if fermes:
                bot.rouvrir_aussitot = True

            positions, flottant = bot.observer(compte)

            if time.time() - dernier_suivi >= 5:
                suivre(compte, positions, flottant)
                dernier_suivi = time.time()

            recul = (bot.equity_debut - compte.equity) / bot.equity_debut
            if recul >= PERTE_MAX_PCT:
                log.warning("COUPE-CIRCUIT : equity a -%.1f %%. Arret.",
                            recul * 100)
                break

            # Levier 2, seuil dur : solder le panier entier. C'est le
            # seul stop qui ait un sens sans stop par position - le
            # risque vit dans le flottant agrege, pas dans une ligne.
            if flottant <= -bot.stop_panier and positions:
                log.warning("STOP PANIER : flottant a %.2f EUR, seuil "
                            "%.2f. Cloture des %d positions.",
                            flottant, -bot.stop_panier, len(positions))
                for p in positions:
                    bot.broker.fermer_position(p, "stop panier")
                time.sleep(1.5)
                for tr in bot.recolter():
                    pass
                bot.derniere_entree = time.time()
                bot.stops += 1
                bot.repos_jusqu_a = time.time() + args.repos
                log.warning("Repos de %.0f min avant de reconstruire "
                            "(%d stop(s) sur la seance).",
                            args.repos / 60, bot.stops)
                if bot.stops >= args.stops_max:
                    log.warning("ARRET : %d stops panier dans la seance. "
                                "Le marche tend contre la strategie.",
                                bot.stops)
                    break
                continue

            # Signaler l'entree et la sortie de pause, pas a chaque tour
            seuil_courant = (bot.pause_panier * SORTIE_PAUSE if bot.en_pause
                             else bot.pause_panier)
            en_pause = flottant <= -seuil_courant
            if en_pause != bot.en_pause:
                if en_pause:
                    log.info("PAUSE : flottant a %.2f EUR. Plus d'ouverture "
                             "jusqu'a ce qu'il remonte.", flottant)
                else:
                    log.info("Reprise : flottant remonte a %.2f EUR.", flottant)
                bot.en_pause = en_pause

            obstacle = bot.obstacle(spread, compte, t.ask, flottant)
            if obstacle is None and bot.est_lheure():
                bot.ouvrir(spread, bot.broker.spec.trade_contract_size)
            elif obstacle and obstacle != dernier_obstacle:
                log.info("En attente : %s", obstacle)
            dernier_obstacle = obstacle

            if time.time() - dernier_bilan >= 120:
                log.info("%d ouvertes | realise %+.2f | flottant %+.2f | "
                         "equity %.2f | marge %.0f %%",
                         len(positions), sum(x.pnl for x in bot.clos),
                         flottant, compte.equity,
                         compte.margin_level if compte.margin else 0)
                dernier_bilan = time.time()

            time.sleep(0.3)

    finally:
        restantes = bot.broker.positions()
        if restantes and args.garder and not fermeture_forcee:
            log.warning("%d position(s) laissee(s) ouverte(s) a la demande "
                        "(--garder), flottant %+.2f EUR. Elles seront "
                        "reprises au prochain lancement.",
                        len(restantes), sum(p.profit for p in restantes))
            restantes = []
        if restantes:
            log.info("Cloture forcee de %d position(s) encore ouverte(s), "
                     "flottant %+.2f EUR", len(restantes),
                     sum(p.profit for p in restantes))
            for p in restantes:
                bot.broker.fermer_position(p, "cloture forcee")
            time.sleep(1.5)
            for tr in bot.recolter():
                pass
        compte = bot.broker.compte()
        if compte:
            suivre(compte, [], 0.0)
        bot.broker.fermer()
        analyser(depuis=debut_seance)

    return 0


if __name__ == "__main__":
    sys.exit(main())
