"""
Banc d'essai a entrees aleatoires — scalping XAUUSD sur MetaTrader 5.

    python xau_banc.py

Le bot ouvre des positions dont le sens est tire a pile ou face, avec
un take profit et un stop loss calcules sur le cout d'execution mesure
a l'instant de l'entree, et une taille de lot proportionnelle aux
capitaux propres du compte.

Il n'y a aucun signal directionnel, et c'est delibere.

Une strategie a entrees aleatoires a une esperance connue d'avance :
elle perd exactement le cout d'execution — spread, commission,
glissement, swap. Ce chiffre est la ligne de base. Tant qu'on ne l'a
pas mesure sur ce courtier, un signal qui perd 3 % par mois reste
indiscernable d'un bon signal paye trop cher : on ne sait pas ce que
coute le simple fait d'entrer et de sortir.

Le banc repond a cette question, et a elle seule. C'est la demarche du
reste du depot — section 4 de PROJET.md, ou chaque seuil vient d'une
mesure et non d'une intuition.

Ce que le journal permettra ensuite de trancher :
  - le cout reel par aller-retour, contre le cout theorique attendu
  - la part du glissement, invisible avant execution
  - la repartition TP / SL, qui doit tomber pres de 50 / 50
  - la derive du capital par trade, en euros

Arret propre par Ctrl+C : les positions ouvertes sont fermees.
"""

import argparse
import logging
import random
import signal
import statistics
import sys
import time
from datetime import datetime

import xau_config as cfg
from xau_broker import BrokerMT5, ErreurBroker, Trade

log = logging.getLogger("xau.banc")


def installer_journal():
    cfg.DOSSIER_LOGS.mkdir(parents=True, exist_ok=True)
    forme = logging.Formatter("%(asctime)s  %(levelname)-7s %(name)-10s %(message)s",
                              datefmt="%H:%M:%S")

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(forme)

    fichier = logging.FileHandler(cfg.FICHIER_JOURNAL, encoding="utf-8")
    fichier.setFormatter(forme)

    racine = logging.getLogger()
    racine.setLevel(logging.INFO)
    racine.handlers = [console, fichier]


class Banc:
    """Entrees aleatoires, garde-fous, et comptabilite de la seance."""

    def __init__(self, broker: BrokerMT5):
        self.broker = broker
        self.des = random.Random(cfg.GRAINE_ALEATOIRE)
        self.jour = None
        self.capitaux_debut = 0.0
        self.trades_jour = 0
        self.circuit_ouvert = False
        self.derniere_entree = 0.0
        self.clos: list[Trade] = []

    # ------------------------------------------------------------------
    # Seance
    # ------------------------------------------------------------------

    def verifier_seance(self):
        """Remet les compteurs a zero au changement de jour."""
        aujourdhui = datetime.now().date()
        if self.jour == aujourdhui:
            return
        compte = self.broker.compte()
        self.jour = aujourdhui
        self.capitaux_debut = compte.equity if compte else 0.0
        self.trades_jour = 0
        self.circuit_ouvert = False
        log.info("Nouvelle seance %s - capitaux de depart %.2f %s",
                 aujourdhui, self.capitaux_debut, self.broker.devise)

    # ------------------------------------------------------------------
    # Garde-fous
    # ------------------------------------------------------------------

    def obstacle(self, spread: float | None) -> str | None:
        """
        Renvoie la raison de ne pas ouvrir, ou None si la voie est libre.

        L'ordre des controles va du moins cher au plus cher : inutile
        d'interroger le compte si l'heure ne s'y prete pas.
        """
        maintenant = datetime.now()

        if not cfg.BANC_ACTIF:
            return "banc desactive"

        if not (cfg.HEURE_DEBUT <= maintenant.hour < cfg.HEURE_FIN):
            return f"hors plage horaire ({cfg.HEURE_DEBUT}h-{cfg.HEURE_FIN}h)"

        if self.circuit_ouvert:
            return "coupe-circuit journalier atteint"

        if self.trades_jour >= cfg.TRADES_MAX_JOUR:
            return f"quota de {cfg.TRADES_MAX_JOUR} trades atteint"

        if len(self.broker.positions()) >= cfg.MAX_POSITIONS:
            return "position deja ouverte"

        if time.time() - self.derniere_entree < cfg.CADENCE_ENTREE_S:
            return None          # simple attente, pas un obstacle a signaler

        if spread is None:
            return "spread pas encore mesure"

        if spread > cfg.SPREAD_MAX_USD:
            return f"spread trop large ({spread:.2f} USD)"

        return None

    def resultat_du_bot(self) -> float:
        """
        Resultat du jour imputable au bot seul, latent compris.

        Volontairement calcule sur les positions au numero magique du
        bot, et non sur les capitaux propres du compte. Le compte peut
        porter des positions ouvertes a la main - c'etait le cas des le
        premier essai, avec 23 lignes deja en place. Un coupe-circuit
        indexe sur l'equity globale se serait declenche sur leurs
        mouvements, en arretant un bot qui n'a rien perdu ; ou pire,
        serait reste muet pendant que le bot creusait, masque par un
        gain venu d'ailleurs.
        """
        realise = sum(t.pnl for t in self.clos)
        latent = sum(p.profit + p.swap for p in self.broker.positions())
        return realise + latent

    def coupe_circuit(self) -> bool:
        """
        Arrete la seance quand la perte du bot depasse le seuil.

        Le latent est compte : attendre la cloture des positions
        laisserait le seuil etre franchi sans que rien ne se declenche.
        """
        if self.circuit_ouvert or not self.capitaux_debut:
            return self.circuit_ouvert

        resultat = self.resultat_du_bot()
        if resultat >= 0:
            return False

        perte = -resultat / self.capitaux_debut
        if perte >= cfg.PERTE_MAX_JOUR_PCT:
            self.circuit_ouvert = True
            log.warning("COUPE-CIRCUIT : %.2f %% de perte sur la seance "
                        "(seuil %.2f %%). Fermeture de tout, plus aucune "
                        "ouverture aujourd'hui.",
                        perte * 100, cfg.PERTE_MAX_JOUR_PCT * 100)
            self.tout_fermer("coupe-circuit")
        return self.circuit_ouvert

    # ------------------------------------------------------------------
    # Entree
    # ------------------------------------------------------------------

    def tenter_entree(self, spread: float):
        broker = self.broker
        t = broker.tick()
        if not t:
            return

        prix = t.ask
        taille_contrat = broker.spec.trade_contract_size
        cout = cfg.cout_aller_retour(spread, taille_contrat)
        dist_tp, dist_sl = cfg.distances(prix, spread, taille_contrat)

        compte = self.broker.compte()
        if not compte:
            return

        lot, perte_max = broker.lot_pour(dist_sl, prix, compte.equity)
        if lot <= 0:
            log.warning("Aucune taille de lot compatible avec le budget de "
                        "risque - entree abandonnee")
            self.derniere_entree = time.time()
            return

        sens = "LONG" if self.des.random() < 0.5 else "SHORT"

        seuil = cfg.reussite_minimale(dist_tp, dist_sl, cout)
        log.info("Entree : TP %.2f / SL %.2f USD  cout %.2f  "
                 "reussite requise %s  risque %.2f %s",
                 dist_tp, dist_sl, cout,
                 f"{seuil:.1%}" if seuil else "inatteignable",
                 perte_max, broker.devise)

        trade = broker.ouvrir(sens, lot, dist_tp, dist_sl, spread, cout)
        self.derniere_entree = time.time()
        if trade or cfg.DRY_RUN:
            self.trades_jour += 1

    # ------------------------------------------------------------------
    # Surveillance
    # ------------------------------------------------------------------

    def surveiller(self):
        """Bornes de duree et de portage, appliquees aux positions vivantes."""
        maintenant = datetime.now()
        for p in self.broker.positions():
            age = self.broker.age_position(p)

            if cfg.FERMER_AVANT_SWAP and maintenant.hour >= cfg.HEURE_SWAP:
                self.broker.fermer_position(p, "avant swap")
                continue

            if age > cfg.DUREE_MAX_S:
                self.broker.fermer_position(p, "expire")

    def tout_fermer(self, motif: str):
        for p in self.broker.positions():
            self.broker.fermer_position(p, motif)

    # ------------------------------------------------------------------
    # Bilan
    # ------------------------------------------------------------------

    def bilan(self):
        """
        Le resultat du banc : cout theorique attendu contre perte reelle.

        L'ecart entre les deux est ce qu'on ne pouvait pas prevoir —
        glissement a l'entree, glissement sur les stops, elargissement
        du spread au moment ou le niveau est touche.
        """
        if not self.clos:
            log.info("Bilan : aucun trade clos pour l'instant")
            return

        n = len(self.clos)
        gagnants = [t for t in self.clos if t.pnl > 0]
        pnl = sum(t.pnl for t in self.clos)
        glissements = [t.glissement for t in self.clos if t.prix_demande]
        spreads = [t.spread_entree for t in self.clos]

        # Ce que le cout theorique laissait attendre : chaque aller-retour
        # coute le spread, converti en devise du compte.
        prix = self.clos[-1].prix_entree or 1.0
        valeur = self.broker.valeur_par_lot(prix)
        attendu = -sum(t.cout_theorique * valeur * t.lot for t in self.clos)

        log.info("-" * 68)
        log.info("BILAN - %d trades clos", n)
        log.info("  Reussite            %d/%d (%.0f %%)",
                 len(gagnants), n, len(gagnants) / n * 100)
        log.info("  Resultat reel       %+.2f %s  (%+.2f par trade)",
                 pnl, self.broker.devise, pnl / n)
        log.info("  Cout theorique      %+.2f %s  (%+.2f par trade)",
                 attendu, self.broker.devise, attendu / n)
        log.info("  Ecart inexplique    %+.2f %s  <- glissement et "
                 "elargissement", pnl - attendu, self.broker.devise)
        if spreads:
            log.info("  Spread median a l'entree  %.3f USD",
                     statistics.median(spreads))
        if glissements:
            log.info("  Glissement moyen          %+.3f USD",
                     statistics.mean(glissements))
        motifs = {}
        for t in self.clos:
            motifs[t.motif] = motifs.get(t.motif, 0) + 1
        log.info("  Sorties             %s",
                 ", ".join(f"{k} {v}" for k, v in sorted(motifs.items())))
        log.info("  Journal detaille    %s", cfg.FICHIER_TRADES)
        log.info("-" * 68)


# ==========================================================================

_arret = False


def _demander_arret(signum, frame):
    global _arret
    _arret = True
    print()
    log.info("Arret demande, fermeture des positions...")


def arguments():
    a = argparse.ArgumentParser(
        description="Banc d'essai a entrees aleatoires sur XAUUSD (MT5).")
    a.add_argument("--duree", type=float, default=0, metavar="SECONDES",
                   help="arret automatique apres ce delai ; 0 = sans limite")
    a.add_argument("--cadence", type=float, default=None, metavar="SECONDES",
                   help=f"delai entre deux entrees (defaut {cfg.CADENCE_ENTREE_S})")
    return a.parse_args()


def main():
    args = arguments()
    if args.cadence is not None:
        cfg.CADENCE_ENTREE_S = args.cadence

    installer_journal()
    signal.signal(signal.SIGINT, _demander_arret)

    log.info("=" * 68)
    log.info("BANC D'ESSAI XAUUSD - entrees aleatoires")
    log.info("=" * 68)

    broker = BrokerMT5()
    try:
        compte = broker.connexion()
    except ErreurBroker as e:
        log.error("%s", e)
        return 1

    if cfg.DRY_RUN:
        log.warning("DRY_RUN actif : aucun ordre ne sera passe. Le banc a "
                    "besoin de vraies executions pour mesurer le "
                    "glissement - passer xau_config.DRY_RUN a False.")

    log.info("Risque par trade %.2f %% (%.2f %s), lot plafonne a %g",
             cfg.RISQUE_PAR_TRADE_PCT * 100,
             compte.equity * cfg.RISQUE_PAR_TRADE_PCT, compte.currency,
             cfg.LOT_MAX)
    log.info("TP = SL = %g x le cout aller-retour, plancher %.2f %%, "
             "cadence %d s", cfg.MULTIPLE_COUT, cfg.TP_MIN_PCT * 100,
             cfg.CADENCE_ENTREE_S)
    log.info("Reussite requise a l'equilibre : %.1f %%  (formule (k+1)/2k)",
             (cfg.MULTIPLE_COUT + 1) / (2 * cfg.MULTIPLE_COUT) * 100)

    etrangeres = broker.positions_etrangeres()
    if etrangeres:
        latent = sum(p.profit for p in etrangeres)
        log.warning("%d position(s) ouverte(s) hors de ce bot sur le compte "
                    "(%.2f %s de latent). Le bot n'y touchera pas : elles "
                    "portent un autre numero magique. Elles consomment "
                    "toutefois de la marge, et le resultat de seance affiche "
                    "ci-dessous ne compte que les trades du bot.",
                    len(etrangeres), latent, broker.devise)

    banc = Banc(broker)
    dernier_bilan = time.time()
    dernier_obstacle = None
    echeance = time.time() + args.duree if args.duree else None
    if echeance:
        log.info("Seance bornee a %.0f s", args.duree)

    try:
        while not _arret:
            if echeance and time.time() >= echeance:
                log.info("Duree de seance atteinte.")
                break
            banc.verifier_seance()

            spread = broker.releve_spread()

            for trade in broker.recolter_fermees():
                banc.clos.append(trade)
                log.info("Clos %s : %+.2f %s en %.0f s (%s)",
                         trade.sens, trade.pnl, broker.devise,
                         trade.duree_s, trade.motif)

            banc.surveiller()

            if not banc.coupe_circuit():
                obstacle = banc.obstacle(spread)
                if obstacle is None and \
                        time.time() - banc.derniere_entree >= cfg.CADENCE_ENTREE_S:
                    banc.tenter_entree(spread)
                elif obstacle and obstacle != dernier_obstacle:
                    log.info("En attente : %s", obstacle)
                dernier_obstacle = obstacle

            if time.time() - dernier_bilan >= cfg.INTERVALLE_BILAN_S:
                banc.bilan()
                dernier_bilan = time.time()

            time.sleep(0.25)

    finally:
        banc.tout_fermer("arret du bot")
        time.sleep(1.0)
        for trade in broker.recolter_fermees():
            banc.clos.append(trade)
        banc.bilan()
        broker.fermer()
        log.info("Bot arrete.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
