"""
Comparatif de geometries de sortie, tous les bras en parallele.

    python xau_comparatif.py --duree 14400
    python xau_comparatif.py --analyse          (relit le journal, ne trade pas)

Tranche par la mesure une question posee le 25/08/2026 : quel couple
TP/SL sert le mieux un scalp sur l'or ?

# Les trois bras compares

  asym5    TP 0,46 / SL 2,32 USD   le TP cinq fois plus proche que le SL
  neutre   TP 2,32 / SL 2,32 USD   la reference symetrique
  asym2    TP 2,32 / SL 4,64 USD   le TP deux fois plus proche que le SL

Les deux bras asymetriques repondent a la meme intuition - rapprocher le
TP en gardant le SL loin - a deux intensites. Le bras neutre sert
d'etalon : sans lui, on ne saurait pas si un ecart vient de la geometrie
ou de la seance.

# Pourquoi en parallele et pas l'un apres l'autre

Deux seances successives ne se comparent pas : le marche n'est pas le
meme a 14 h et a 18 h, et l'ecart mesure melangerait l'effet du reglage
avec celui du regime de marche. Les trois tournent donc en meme temps,
chacun avec son propre numero magique, et voient tick pour tick les
memes prix.

Chaque bras rouvre des qu'il est a plat, sans attendre les autres : le
bras serre boucle en quelques secondes la ou les autres mettent une
minute, et cette difference de cadence est justement ce qu'on mesure.

# La formule que ce script verifie

Sur un achat, MT5 execute au Ask mais declenche TP et SL sur le Bid : la
position demarre un spread entier en arriere dans le repere ou les
barrieres sont lues. Il en resulte, pour un TP a distance t et un SL a
distance l :

    reussite attendue = (l - spread) / (t + l)
    esperance         = -spread,  quel que soit le couple (t, l)

La premiere formule dit que rapprocher le TP fait chuter le taux de
reussite, et que l'eloigner du SL le fait monter. La seconde dit que
cela ne change rien au resultat. Le script affiche les deux cote a cote
avec la mesure reelle, et laisse les chiffres trancher.

# La mesure qui decide

Le resultat par trade ne suffit pas : si deux bras perdent autant par
trade, celui qui en fait dix fois plus perd dix fois plus vite. Le
chiffre decisif est le resultat **par heure**.

Le sens est tire a pile ou face dans chaque bras : on mesure le cout
d'une geometrie de sortie, pas la qualite d'un signal.
"""

import argparse
import csv
import logging
import math
import signal
import statistics
import sys
import time
from datetime import datetime

import xau_config as cfg
from xau_broker import BrokerMT5, ErreurBroker, Trade

log = logging.getLogger("xau.comparatif")

FICHIER = cfg.DOSSIER_LOGS / "xau_comparatif.csv"

# nom, objectif du TP, rapport SL/TP, numero magique.
# L'objectif vaut "cout" (indexe sur le spread mesure) ou une part du
# prix. Les numeros magiques sont distincts : les bras cohabitent sur le
# compte sans se voir, et n'iront jamais fermer la position d'un autre.
BRAS_DEFAUT = [
    ("asym5",  "0.0001", 5.0, 20260826),   # TP 0,46 / SL 2,32
    ("neutre", "cout",   1.0, 20260827),   # TP 2,32 / SL 2,32, la reference
    ("asym2",  "cout",   2.0, 20260828),   # TP 2,32 / SL 4,64
]

# Lot minimal du courtier : la comparaison porte sur la geometrie des
# sorties, que la taille ne change pas. Autant rester leger en marge,
# les bras etant ouverts simultanement.
LOT = 0.01

REPOS_S = 3          # delai apres cloture avant de rouvrir
DUREE_MAX_S = 900    # au-dela, le marche s'est fige : on solde
TRADES_MAX = 6000
PERTE_MAX_PCT = 0.05


# ==========================================================================
# Un bras de l'experience
# ==========================================================================

class Bras:

    def __init__(self, nom, objectif, ratio_sl, magic):
        self.nom = nom
        self.objectif = objectif        # "cout" ou une part du prix
        self.ratio_sl = ratio_sl
        self.broker = BrokerMT5(magic=magic, archiver_auto=False)
        self.clos: list[Trade] = []
        self.prochain_long = True
        self.libre_a = 0.0

    def distances(self, prix, spread, contrat):
        """Renvoie (distance TP, distance SL) en USD."""
        if self.objectif == "cout":
            tp, _ = cfg.distances(prix, spread, contrat)
        else:
            tp = prix * float(self.objectif)
        return tp, tp * self.ratio_sl

    def libelle(self, prix, spread, contrat):
        t, l = self.distances(prix, spread, contrat)
        return f"TP {t:.2f} / SL {l:.2f} USD"

    def peut_ouvrir(self):
        return (not self.broker.positions()) and time.time() >= self.libre_a

    def ouvrir(self, prix, spread, contrat):
        t, l = self.distances(prix, spread, contrat)
        cout = cfg.cout_aller_retour(spread, contrat)
        sens = "LONG" if self.prochain_long else "SHORT"
        trade = self.broker.ouvrir(sens, LOT, t, l, spread, cout)
        self.prochain_long = not self.prochain_long
        self.libre_a = time.time() + REPOS_S
        return trade

    def surveiller(self):
        for p in self.broker.positions():
            if self.broker.age_position(p) > DUREE_MAX_S:
                self.broker.fermer_position(p, "expire")

    def recolter(self):
        neufs = self.broker.recolter_fermees()
        self.clos.extend(neufs)
        for t in neufs:
            archiver(self.nom, self.ratio_sl, t)
        return neufs

    def resultat(self):
        realise = sum(t.pnl for t in self.clos)
        latent = sum(p.profit + p.swap for p in self.broker.positions())
        return realise + latent


# ==========================================================================
# Journal
# ==========================================================================

COLONNES = ["horodatage", "bras", "ratio_sl", "sens", "lot", "prix_entree",
            "prix_sortie", "dist_tp", "dist_sl", "spread_entree",
            "cout_theorique", "glissement", "duree_s", "pnl", "motif"]


def archiver(bras, ratio_sl, t: Trade):
    cfg.DOSSIER_LOGS.mkdir(parents=True, exist_ok=True)
    neuf = not FICHIER.exists()
    with FICHIER.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";")
        if neuf:
            w.writerow(COLONNES)
        w.writerow([
            datetime.fromtimestamp(t.ferme_le).isoformat(timespec="seconds"),
            bras, f"{ratio_sl:g}", t.sens, f"{t.lot:g}",
            f"{t.prix_entree:.2f}", f"{t.prix_sortie:.2f}",
            f"{abs(t.tp - t.prix_entree):.2f}",
            f"{abs(t.sl - t.prix_entree):.2f}",
            f"{t.spread_entree:.3f}", f"{t.cout_theorique:.3f}",
            f"{t.glissement:.3f}", f"{t.duree_s:.0f}",
            f"{t.pnl:.2f}", t.motif,
        ])


# ==========================================================================
# Lecture des resultats
# ==========================================================================

def taux_implicite(lignes):
    """
    Valeur en euros d'un mouvement de 1 USD sur 1 lot, deduite des trades.

    Plutot que de coder 85,69 en dur - mesure un jour donne, fausse le
    lendemain des que l'euro bouge - on la relit dans le journal : le
    resultat vaut distance x lot x 100 x taux, tout y est.
    """
    taux = []
    for l in lignes:
        d = float(l["dist_tp"]) if float(l["pnl"]) > 0 else float(l["dist_sl"])
        lot, pnl = float(l["lot"]), abs(float(l["pnl"]))
        if d > 0 and lot > 0 and pnl > 0:
            taux.append(pnl / (d * lot * 100))
    return statistics.median(taux) if taux else 0.857


def analyser(depuis: datetime = None, span_force: float = None):
    """
    Compare les bras sur le journal accumule.

    `depuis` ecarte les seances precedentes : le journal s'accumule d'un
    lancement a l'autre, et melanger deux seances fausserait le resultat
    horaire, qui est le chiffre decisif.
    """
    if not FICHIER.exists():
        print(f"  Aucun journal a {FICHIER}. Lancer d'abord une seance.")
        return

    lignes = list(csv.DictReader(FICHIER.open(encoding="utf-8"), delimiter=";"))
    if depuis:
        lignes = [l for l in lignes
                  if datetime.fromisoformat(l["horodatage"]) >= depuis]
    if not lignes:
        print("  Journal vide, ou aucun trade sur la periode demandee.")
        return

    taux = taux_implicite(lignes)
    # "neutre#2" et "neutre#3" sont le meme reglage : on les reunit.
    par_bras = {}
    for l in lignes:
        par_bras.setdefault(l["bras"].split("#")[0], []).append(l)

    dates = sorted(datetime.fromisoformat(l["horodatage"]) for l in lignes)
    span_h = max((dates[-1] - dates[0]).total_seconds() / 3600, 1 / 60)
    if span_force:
        span_h = max(span_force, 1 / 60)

    print()
    print("=" * 78)
    print(f"  COMPARATIF DES GEOMETRIES DE SORTIE - {len(lignes)} trades")
    print(f"  Periode : {span_h:.2f} h"
          f"   ({dates[0]:%d/%m %H:%M} -> {dates[-1]:%d/%m %H:%M})")
    print("=" * 78)

    resume = {}
    for nom, L in sorted(par_bras.items()):
        pnl = [float(l["pnl"]) for l in L]
        n = len(pnl)
        t = statistics.median(float(l["dist_tp"]) for l in L)
        l_ = statistics.median(float(l["dist_sl"]) for l in L)
        spread = statistics.median(float(x["spread_entree"]) for x in L)
        gagnants = sum(1 for p in pnl if p > 0)
        moy = statistics.mean(pnl)
        et = statistics.stdev(pnl) / math.sqrt(n) if n > 1 else float("nan")
        cout_eur = statistics.mean(float(x["cout_theorique"]) * float(x["lot"])
                                   * 100 * taux for x in L)

        # Prediction : la position demarre un spread en arriere dans le
        # repere ou les barrieres sont lues (Ask a l'entree, Bid au
        # declenchement pour un achat).
        p_prevu = max(0.0, (l_ - spread) / (t + l_)) if (t + l_) else 0.0
        # Marge d'erreur du taux observe, pour savoir si l'ecart compte
        se_p = math.sqrt(p_prevu * (1 - p_prevu) / n) if n else float("nan")

        # Le point mort : p x TP = (1-p) x SL. C'est LUI qu'il faut
        # battre pour gagner de l'argent, pas la prevision de marche
        # aleatoire. Un bras peut depasser nettement la prevision et
        # rester sous le point mort : il aura l'air d'infirmer la
        # theorie tout en perdant.
        p_mort = l_ / (t + l_) if (t + l_) else 0.0
        se_m = math.sqrt(p_mort * (1 - p_mort) / n) if n else float("nan")
        z_mort = (gagnants / n - p_mort) / se_m if se_m else 0.0

        # Decomposition par sens : une derive du marche pendant la
        # seance profite a un cote et penalise l'autre. Sans ce
        # decoupage, elle se lit comme un avantage de geometrie.
        sens = {}
        for x in L:
            k = x["sens"]
            sens.setdefault(k, []).append(float(x["pnl"]))

        resume[nom] = dict(n=n, total=sum(pnl), moy=moy, et=et, tp=t, sl=l_,
                           gagnants=gagnants, cout=cout_eur, spread=spread,
                           p_prevu=p_prevu, se_p=se_p, sens=sens,
                           p_mort=p_mort, z_mort=z_mort,
                           par_h=sum(pnl) / span_h, trades_h=n / span_h,
                           duree=statistics.median(float(x["duree_s"]) for x in L))

        print()
        print(f"  BRAS {nom.upper():<8} TP {t:.2f} / SL {l_:.2f} USD"
              f"   (rapport {l_/t:.1f})" if t else f"  BRAS {nom.upper()}")
        print(f"    Trades                {n}   ({n/span_h:.0f} par heure,"
              f" duree mediane {resume[nom]['duree']:.0f} s)")
        print(f"    Reussite              {gagnants}/{n} = {gagnants/n:.1%}"
              f"   prevue {p_prevu:.1%}   point mort {p_mort:.1%}")
        for k in sorted(sens):
            v = sens[k]
            gg = sum(1 for x in v if x > 0)
            print(f"      dont {k:<6}{len(v):>4} trades"
                  f"   {gg/len(v):>6.1%} de reussite   {sum(v):+7.2f} EUR")
        print(f"    Resultat total        {sum(pnl):+.2f} EUR")
        print(f"    Par trade             {moy:+.4f} EUR"
              + (f"   +/- {et:.4f}" if n > 1 else "   (un seul trade)"))
        print(f"    Cout theorique/trade  {-cout_eur:+.4f} EUR")
        print(f"    PAR HEURE             {sum(pnl)/span_h:+.2f} EUR")

    _verdict(resume)


def _verdict(resume):
    if len(resume) < 2:
        print("\n  Un seul bras a produit des trades : rien a comparer.")
        return

    print()
    print("-" * 78)
    print("  VERDICT")
    print("-" * 78)

    print(f"\n  {'bras':<8}{'TP/SL':>12}{'trades/h':>10}{'reussite':>11}"
          f"{'par trade':>12}{'PAR HEURE':>12}")
    print("  " + "-" * 65)
    for nom, r in sorted(resume.items(), key=lambda kv: -kv[1]["par_h"]):
        print(f"  {nom:<8}{r['tp']:.2f}/{r['sl']:.2f}".ljust(22)
              + f"{r['trades_h']:>8.0f}"
              + f"{r['gagnants']/r['n']:>11.1%}"
              + f"{r['moy']:>12.4f}"
              + f"{r['par_h']:>12.2f}")

    print("\n  1. Chaque bras bat-il SON point mort ?")
    print("     La seule question qui decide d'un gain. Battre la prevision")
    print("     de marche aleatoire ne suffit pas : il faut depasser le taux")
    print("     ou les gains compensent les pertes. Un bras peut s'ecarter")
    print("     nettement de la prevision et rester sous son point mort.")
    for nom, r in sorted(resume.items()):
        if r["n"] < 2:
            print(f"     {nom:<8} trop peu de trades")
            continue
        obs = r["gagnants"] / r["n"]
        z = r["z_mort"]
        pv = 0.5 * math.erfc(z / math.sqrt(2))
        if z < 0:
            verdict = "SOUS le point mort"
        elif pv < 0.05:
            verdict = "AU-DESSUS, significatif"
        else:
            verdict = f"au-dessus mais dans le bruit (p = {pv:.0%})"
        print(f"     {nom:<8} observe {obs:>6.1%}   point mort {r['p_mort']:>6.1%}"
              f"   {z:>+5.2f} sigma   {verdict}")

    print("\n  1ter. Estimation neutralisee de la derive")
    print("     Une derive aide un sens et penalise l'autre a peu pres")
    print("     autant : moyenner les deux cotes l'annule au premier ordre.")
    print("     C'est le chiffre le moins contaminable du tableau.")
    for nom, r in sorted(resume.items()):
        cotes = [v for v in r["sens"].values() if v]
        if len(cotes) < 2:
            print(f"     {nom:<8} un seul sens joue, pas de neutralisation")
            continue
        taux = [sum(1 for x in v if x > 0) / len(v) for v in cotes]
        neutre = sum(taux) / len(taux)
        se = (math.sqrt(r["p_mort"] * (1 - r["p_mort"]) / r["n"])
              if r["n"] else float("nan"))
        z = (neutre - r["p_mort"]) / se if se else 0.0
        pv = 0.5 * math.erfc(z / math.sqrt(2))
        etat = ("SOUS le point mort" if z < 0
                else "au-dessus, significatif" if pv < 0.05
                else f"au-dessus mais dans le bruit (p = {pv:.0%})")
        print(f"     {nom:<8} {neutre:>6.1%}   point mort {r['p_mort']:>6.1%}"
              f"   {z:>+5.2f} sigma   {etat}")

    print("\n  1bis. Le resultat vient-il d'un seul cote du marche ?")
    print("     Une derive pendant la seance fait gagner un sens et perdre")
    print("     l'autre. Un bras qui ne gagne que d'un cote a un avantage")
    print("     directionnel, pas geometrique : il s'inversera au prochain")
    print("     retournement.")
    for nom, r in sorted(resume.items()):
        parts = []
        for k in sorted(r["sens"]):
            v = r["sens"][k]
            gg = sum(1 for x in v if x > 0)
            parts.append(f"{k} {sum(v):+7.2f} ({gg/len(v):.0%})")
        print(f"     {nom:<8} {'   '.join(parts)}")

    print("\n  2. L'esperance est-elle la meme partout ?")
    print("     Si oui, changer la geometrie ne change que la vitesse a")
    print("     laquelle le cout est paye, pas le resultat par trade.")
    for nom, r in sorted(resume.items()):
        if r["n"] < 2:
            continue
        # distance entre le resultat mesure et le cout theorique
        ecart = abs(r["moy"] + r["cout"]) / r["et"] if r["et"] else 0
        verdict = ("compatible avec -cout" if ecart < 2
                   else "S'ECARTE DU COUT THEORIQUE")
        print(f"     {nom:<8} mesure {r['moy']:+.4f}   cout {-r['cout']:+.4f}"
              f"   ecart {ecart:.1f} sigma   {verdict}")

    print("\n  3. Combien coute chaque bras a l'heure ?")
    for nom, r in sorted(resume.items(), key=lambda kv: kv[1]["cout"] * kv[1]["trades_h"]):
        print(f"     {nom:<8} {-r['cout']*r['trades_h']:>8.2f} EUR/h de cout"
              f"   ({r['trades_h']:.0f} trades/h)")

    meilleur = max(resume.items(), key=lambda kv: kv[1]["par_h"])
    pire = min(resume.items(), key=lambda kv: kv[1]["par_h"])
    n_min = min(r["n"] for r in resume.values())
    print()
    if n_min < 100:
        print(f"  Le bras le moins fourni n'a que {n_min} trades : ces classements")
        print(f"  sont encore du bruit. Laisser tourner plus longtemps.")
    else:
        print(f"  Sur cette seance : {meilleur[0]} devant, {pire[0]} derriere,")
        print(f"  soit {meilleur[1]['par_h'] - pire[1]['par_h']:+.2f} EUR/h d'ecart.")
    print("=" * 78)


# ==========================================================================

_arret = False


def _demander_arret(signum, frame):
    global _arret
    _arret = True
    print()
    log.info("Arret demande, fermeture des positions de tous les bras...")


def main():
    a = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    a.add_argument("--duree", type=float, default=0,
                   help="secondes de seance ; 0 = jusqu'a Ctrl+C")
    a.add_argument("--analyse", action="store_true",
                   help="relit le journal et s'arrete, sans rien trader")
    a.add_argument("--bras", action="append", metavar="NOM:OBJECTIF:RATIO",
                   help="remplace les bras par defaut ; objectif = 'cout' "
                        "ou une part du prix. Repetable.")
    a.add_argument("--copies", type=int, default=1, metavar="N",
                   help="lance N exemplaires independants de chaque bras, "
                        "pour accumuler les trades N fois plus vite. Les "
                        "exemplaires sont regroupes a l'analyse.")
    args = a.parse_args()

    if args.analyse:
        analyser()
        return 0

    definitions = BRAS_DEFAUT
    if args.bras:
        definitions = []
        for i, spec in enumerate(args.bras):
            nom, objectif, ratio = spec.split(":")
            definitions.append((nom, objectif, float(ratio), 20260900 + i))

    # Un bras a TP large ne produit qu'une trentaine de trades par heure :
    # trop peu pour trancher en une seance courte. Plusieurs exemplaires
    # ouvrent a des instants differents, donc echantillonnent le meme
    # marche en parallele sans se gener.
    if args.copies > 1:
        etendues = []
        for j, (nom, objectif, ratio, magic) in enumerate(definitions):
            for c in range(args.copies):
                etendues.append((f"{nom}#{c+1}", objectif, ratio,
                                 magic + 1000 * c))
        definitions = etendues

    cfg.DOSSIER_LOGS.mkdir(parents=True, exist_ok=True)
    forme = logging.Formatter("%(asctime)s  %(levelname)-7s %(message)s",
                              datefmt="%H:%M:%S")
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(forme)
    fich = logging.FileHandler(cfg.DOSSIER_LOGS / "xau_comparatif.log",
                               encoding="utf-8")
    fich.setFormatter(forme)
    racine = logging.getLogger()
    racine.setLevel(logging.INFO)
    racine.handlers = [console, fich]

    signal.signal(signal.SIGINT, _demander_arret)

    log.info("=" * 70)
    log.info("COMPARATIF DES GEOMETRIES DE SORTIE - tous les bras en parallele")
    log.info("=" * 70)

    bras = [Bras(n, o, r, m) for n, o, r, m in definitions]

    try:
        compte = bras[0].broker.connexion()
        for b in bras[1:]:
            b.broker.connexion()
    except ErreurBroker as e:
        log.error("%s", e)
        return 1

    if cfg.DRY_RUN:
        log.warning("DRY_RUN actif : aucun ordre ne partira, donc aucune "
                    "mesure. Passer xau_config.DRY_RUN a False.")

    marche = bras[0].broker
    capitaux_debut = compte.equity
    for b in bras:
        log.info("Bras %-8s objectif %-8s rapport SL/TP %.1f  magic %d",
                 b.nom, b.objectif, b.ratio_sl, b.broker.magic)
    log.info("Lot %g par bras, repos %d s, garde-fous : %d trades, "
             "coupe-circuit %.0f %%", LOT, REPOS_S, TRADES_MAX,
             PERTE_MAX_PCT * 100)

    debut_seance = datetime.now()
    echeance = time.time() + args.duree if args.duree else None
    dernier_bilan = time.time()

    try:
        while not _arret:
            if echeance and time.time() >= echeance:
                log.info("Duree de seance atteinte.")
                break

            spread = marche.releve_spread()
            t = marche.tick()

            for b in bras:
                b.surveiller()
                for tr in b.recolter():
                    log.info("[%s] %s clos %+.2f EUR en %.0f s (%s)",
                             b.nom, tr.sens, tr.pnl, tr.duree_s, tr.motif)

            total = sum(len(b.clos) for b in bras)
            resultat = sum(b.resultat() for b in bras)

            if capitaux_debut and -resultat / capitaux_debut >= PERTE_MAX_PCT:
                log.warning("COUPE-CIRCUIT : %.2f %% de perte. Arret.",
                            -resultat / capitaux_debut * 100)
                break
            if total >= TRADES_MAX:
                log.info("Quota de %d trades atteint.", TRADES_MAX)
                break

            if spread is not None and t and spread <= cfg.SPREAD_MAX_USD:
                contrat = marche.spec.trade_contract_size
                for b in bras:
                    if b.peut_ouvrir():
                        b.ouvrir(t.ask, spread, contrat)

            if time.time() - dernier_bilan >= 300:
                for b in bras:
                    log.info("[%s] %d trades, %+.2f EUR",
                             b.nom, len(b.clos), b.resultat())
                dernier_bilan = time.time()

            time.sleep(0.2)

    finally:
        for b in bras:
            for p in b.broker.positions():
                b.broker.fermer_position(p, "fin de seance")
        time.sleep(1.5)
        for b in bras:
            b.recolter()
        marche.fermer()
        analyser(depuis=debut_seance,
                 span_force=(datetime.now() - debut_seance).total_seconds() / 3600)

    return 0


if __name__ == "__main__":
    sys.exit(main())
