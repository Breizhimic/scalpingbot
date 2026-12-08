"""
Connecteur MetaTrader 5 pour le scalper XAUUSD.

Dialogue avec le terminal MT5 tournant en local, via le paquet officiel
MetaTrader5 (Windows uniquement). Le meme code vaut pour un compte demo
et un compte reel : c'est le terminal qui decide, et xau_config verrouille
le reel tant qu'on ne l'a pas explicitement autorise.

Responsabilites :
  - ouvrir et verifier le lien avec le terminal
  - retrouver le symbole or quel que soit le suffixe du courtier
  - tenir une mediane glissante du spread
  - convertir un risque en euros en une taille de lot
  - passer les ordres, suivre les positions, les fermer
  - archiver chaque trade avec son cout reel dans un CSV

Deux pieges de l'API sont traites ici, tous deux silencieux :

  1. trade_tick_value n'est pas toujours converti dans la devise du
     depot. Sur MetaQuotes-Demo il annonce 0,10 la ou le serveur calcule
     85,69 EUR. La taille de lot passe donc par order_calc_profit.

  2. Le mode de remplissage accepte varie selon le courtier. Un ordre
     envoye avec le mauvais est rejete par le code 10030, sans indice
     sur la cause. Il est lu dans le masque filling_mode du symbole.
"""

import csv
import logging
import math
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime

import MetaTrader5 as mt5

import xau_config as cfg

log = logging.getLogger("xau.broker")


# Noms sous lesquels les courtiers publient l'or.
NOMS_OR = [
    "XAUUSD", "XAUUSD.m", "XAUUSDm", "XAUUSD.raw", "XAUUSD_raw",
    "XAUUSD.a", "XAUUSD.i", "XAUUSD+", "XAUUSD#", "XAUUSDx",
    "GOLD", "GOLD.m", "GOLDm", "Gold", "XAUUSD.pro", "XAUUSD.ecn",
]

RETCODES_OK = (mt5.TRADE_RETCODE_DONE,
               mt5.TRADE_RETCODE_DONE_PARTIAL,
               mt5.TRADE_RETCODE_PLACED)


class ErreurBroker(Exception):
    """Le bot ne peut pas travailler dans ces conditions."""


@dataclass
class Trade:
    """Un aller-retour, de l'ouverture a la cloture."""
    position_id: int
    sens: str                   # "LONG" ou "SHORT"
    lot: float
    prix_entree: float
    tp: float
    sl: float
    spread_entree: float
    cout_theorique: float       # USD par once, spread + commission
    ouvert_le: float            # horloge locale, pour les bornes de duree
    ouvert_le_serveur: float = 0.0   # horloge du courtier, pour la duree reelle
    prix_demande: float = 0.0   # avant execution, pour mesurer le glissement
    prix_sortie: float = 0.0
    ferme_le: float = 0.0
    pnl: float = 0.0            # devise du compte, commission et swap inclus
    commission: float = 0.0
    swap: float = 0.0
    motif: str = ""

    @property
    def glissement(self) -> float:
        """Ecart entre le prix demande et le prix obtenu, en USD."""
        if not self.prix_demande:
            return 0.0
        ecart = self.prix_entree - self.prix_demande
        return ecart if self.sens == "LONG" else -ecart

    @property
    def duree_s(self) -> float:
        """
        Duree reelle de la position, en secondes.

        Les deux horodatages viennent de l'horloge du courtier. La
        premiere seance a montre pourquoi : ouvert_le etait pris en
        heure locale et ferme_le sur l'horodatage de la transaction,
        exprime dans le fuseau du serveur. Le journal annoncait trois
        heures de detention la ou les positions vivaient deux minutes,
        et la borne DUREE_MAX_S de 1800 s semblait ignoree.
        """
        if self.ouvert_le_serveur and self.ferme_le:
            return max(0.0, self.ferme_le - self.ouvert_le_serveur)
        return max(0.0, time.time() - self.ouvert_le)


class BrokerMT5:

    def __init__(self, magic: int = None, archiver_auto: bool = True):
        """
        `magic` identifie les positions de cette instance. Le laisser a
        None reprend celui de la configuration.

        Deux instances aux numeros differents cohabitent sur le meme
        compte sans se voir : c'est ce qui permet de faire tourner deux
        reglages en parallele sur le meme marche, seul moyen de les
        comparer sans que l'ecart de conditions ne pollue la mesure.
        """
        self.magic = cfg.MAGIC if magic is None else magic
        self.archiver_auto = archiver_auto
        self.symbole = None          # nom chez ce courtier
        self.spec = None             # symbol_info, relu a la demande
        self.devise = "?"
        self.remplissage = None
        self._spreads = deque(maxlen=cfg.SPREAD_ECHANTILLON)
        self._ouverts: dict[int, Trade] = {}
        self._csv_pret = False

    # ------------------------------------------------------------------
    # Cycle de vie
    # ------------------------------------------------------------------

    def connexion(self):
        """
        Ouvre le lien et refuse de continuer si une condition manque.

        Chaque verification correspond a un echec deja vu : terminal
        ferme, compte jamais connecte, AutoTrading laisse sur off (le
        bouton de la barre d'outils), compte reel atteint par erreur.
        """
        # Lancer le terminal designe plutot que le premier venu : deux
        # installations cohabitent sur cette machine, et se connecter au
        # mauvais compte serait silencieux.
        chemin = getattr(cfg, "CHEMIN_MT5", None)
        demarre = mt5.initialize(path=chemin) if chemin else mt5.initialize()

        if not demarre:
            code, message = mt5.last_error()
            ou = f" ({chemin})" if chemin else ""
            raise ErreurBroker(
                f"Terminal MT5 injoignable{ou} : {message} (code {code}). "
                "Ouvrir MetaTrader 5 et se connecter a un compte, en "
                "cochant l'enregistrement du mot de passe pour que le bot "
                "puisse le relancer seul.")

        compte = mt5.account_info()
        if compte is None:
            raise ErreurBroker(
                "Aucun compte connecte dans le terminal. "
                "Fichier > Se connecter a un compte de trading.")

        self.devise = compte.currency
        reel = compte.trade_mode == 2

        if reel and not cfg.AUTORISER_COMPTE_REEL:
            raise ErreurBroker(
                f"Le terminal est connecte au compte REEL {compte.login} "
                f"({compte.company}). xau_config.AUTORISER_COMPTE_REEL vaut "
                "False : le bot s'arrete. Basculer sur un compte demo, ou "
                "changer ce reglage en connaissance de cause.")

        terminal = mt5.terminal_info()
        if not cfg.DRY_RUN:
            if terminal and not terminal.trade_allowed:
                raise ErreurBroker(
                    "Le trading automatique est desactive dans le terminal. "
                    "Cliquer sur le bouton AutoTrading de la barre d'outils "
                    "MT5 - sans lui, tout ordre est rejete (code 10027).")
            if not compte.trade_allowed:
                raise ErreurBroker(
                    "Le courtier interdit le trading sur ce compte.")

        self._resoudre_symbole()

        genre = {0: "DEMO", 1: "CONCOURS", 2: "REEL"}.get(compte.trade_mode, "?")
        log.info("Connecte : %s / %s, compte %s (%s), %.2f %s",
                 compte.company, compte.server, compte.login, genre,
                 compte.equity, compte.currency)
        log.info("Symbole : %s, lot %g a %g par pas de %g",
                 self.symbole, self.spec.volume_min,
                 self.spec.volume_max, self.spec.volume_step)
        return compte

    def _resoudre_symbole(self):
        nom = cfg.SYMBOLE
        if nom is None:
            for candidat in NOMS_OR:
                if mt5.symbol_info(candidat) is not None:
                    nom = candidat
                    break
        if nom is None:
            tous = mt5.symbols_get() or []
            trouves = [s.name for s in tous if "XAU" in s.name.upper()]
            if trouves:
                nom = trouves[0]
                log.warning("Nom d'or non standard, retenu : %s "
                            "(candidats : %s)", nom, trouves)
        if nom is None:
            raise ErreurBroker(
                "Aucun symbole or chez ce courtier. "
                "Verifier dans MT5 : Affichage > Symboles > Metaux.")

        if not mt5.symbol_select(nom, True):
            raise ErreurBroker(f"Impossible d'activer {nom} dans le Market Watch.")

        self.symbole = nom
        self.spec = mt5.symbol_info(nom)
        self.remplissage = self._mode_remplissage(self.spec)

    @staticmethod
    def _mode_remplissage(spec):
        """
        Traduit le masque du symbole en mode d'ordre accepte.

        Les deux echelles ne coincident pas : cote symbole, FOK vaut 1
        et IOC vaut 2 ; cote ordre, FOK vaut 0 et IOC vaut 1. Confondre
        les deux donne un rejet 10030 (Unsupported filling mode).
        """
        masque = spec.filling_mode
        if masque & 1:
            return mt5.ORDER_FILLING_FOK
        if masque & 2:
            return mt5.ORDER_FILLING_IOC
        return mt5.ORDER_FILLING_RETURN

    def fermer(self):
        mt5.shutdown()

    # ------------------------------------------------------------------
    # Marche
    # ------------------------------------------------------------------

    def tick(self):
        return mt5.symbol_info_tick(self.symbole)

    def compte(self):
        return mt5.account_info()

    def age_position(self, position) -> float:
        """
        Age d'une position, en secondes.

        Les deux horodatages sont pris sur l'horloge du serveur : celui
        de la position et celui du dernier tick. Les comparer a
        time.time() serait faux — MT5 exprime position.time dans le
        fuseau du courtier, souvent decale de deux ou trois heures de
        l'heure locale. Une borne de duree calculee ainsi fermerait
        toutes les positions des l'ouverture, ou aucune jamais.
        """
        t = self.tick()
        if not t:
            return 0.0
        return max(0.0, t.time - position.time)

    def releve_spread(self) -> float | None:
        """
        Ajoute un releve et renvoie la mediane glissante.

        Un spread isole est trop bruite pour decider : sur l'or il
        oscille d'un tick a l'autre entre 0,14 et 0,48 USD. La mediane
        sur quelques dizaines de ticks est ce sur quoi le TP est calcule.
        """
        t = self.tick()
        if not t or t.ask <= 0 or t.bid <= 0:
            return None
        self._spreads.append(t.ask - t.bid)
        if len(self._spreads) < 5:
            return None
        ordonnes = sorted(self._spreads)
        milieu = len(ordonnes) // 2
        if len(ordonnes) % 2:
            return ordonnes[milieu]
        return (ordonnes[milieu - 1] + ordonnes[milieu]) / 2

    def valeur_par_lot(self, prix: float, mouvement: float = 1.0) -> float:
        """
        Ce que rapporte un mouvement de `mouvement` USD sur 1 lot, dans
        la devise du compte.

        Passe par le serveur plutot que par trade_tick_value, qui n'est
        pas fiable (voir l'en-tete du module).
        """
        v = mt5.order_calc_profit(mt5.ORDER_TYPE_BUY, self.symbole, 1.0,
                                  prix, prix + mouvement)
        if v is None or v <= 0:
            log.warning("order_calc_profit muet, repli sur la taille du "
                        "contrat - la conversion de devise est ignoree")
            return self.spec.trade_contract_size * mouvement
        return v

    # ------------------------------------------------------------------
    # Dimensionnement
    # ------------------------------------------------------------------

    def lot_pour(self, distance_sl: float, prix: float,
                 capitaux: float) -> tuple[float, float]:
        """
        Traduit un budget de risque en taille de lot.

        Renvoie (lot, perte_si_sl). Un lot nul signifie qu'aucune taille
        ne respecte a la fois le minimum du courtier et le budget : le
        trade doit etre abandonne.
        """
        budget = capitaux * cfg.RISQUE_PAR_TRADE_PCT
        perte_par_lot = distance_sl * self.valeur_par_lot(prix)
        if perte_par_lot <= 0:
            return 0.0, 0.0

        brut = budget / perte_par_lot
        lot = self._normaliser_lot(brut)
        if lot <= 0:
            return 0.0, 0.0

        perte = lot * perte_par_lot

        # Le lot minimum du courtier peut a lui seul depasser le budget.
        # Le signaler plutot que de laisser passer un risque non voulu.
        if perte > budget and cfg.REFUSER_SI_RISQUE_DEPASSE:
            log.warning("Lot minimum %g = %.2f %s de risque, au-dessus du "
                        "budget de %.2f %s. Trade abandonne.",
                        lot, perte, self.devise, budget, self.devise)
            return 0.0, perte

        return lot, perte

    def _normaliser_lot(self, lot: float) -> float:
        """Ramene au pas du courtier, par le bas — jamais plus de risque."""
        s = self.spec
        lot = min(lot, s.volume_max, cfg.LOT_MAX)
        pas = s.volume_step or 0.01
        lot = math.floor(lot / pas + 1e-9) * pas
        lot = round(lot, 8)
        return lot if lot >= s.volume_min else 0.0

    # ------------------------------------------------------------------
    # Ordres
    # ------------------------------------------------------------------

    def ouvrir(self, sens: str, lot: float, dist_tp: float, dist_sl: float,
               spread: float, cout: float) -> Trade | None:
        """
        Passe un ordre au marche, take profit et stop loss attaches.

        Les deux niveaux sont poses par le serveur : ils survivent a une
        coupure du bot ou du reseau, contrairement a une surveillance
        cote client.
        """
        self.spec = mt5.symbol_info(self.symbole)
        t = self.tick()
        if not t:
            log.warning("Pas de cotation, ouverture annulee")
            return None

        # Une distance nulle signifie "aucun niveau". MT5 code cette
        # absence par la valeur 0.0 dans la requete. Calculer un niveau
        # a distance nulle poserait au contraire un stop exactement sur
        # le prix d'entree, declenche des le premier tick.
        sans_sl = dist_sl <= 0
        sans_tp = dist_tp <= 0

        d = self.spec.digits
        if sens == "LONG":
            type_ordre, prix = mt5.ORDER_TYPE_BUY, t.ask
            tp = 0.0 if sans_tp else prix + dist_tp
            sl = 0.0 if sans_sl else prix - dist_sl
        else:
            type_ordre, prix = mt5.ORDER_TYPE_SELL, t.bid
            tp = 0.0 if sans_tp else prix - dist_tp
            sl = 0.0 if sans_sl else prix + dist_sl

        prix, tp, sl = round(prix, d), round(tp, d), round(sl, d)

        # Le courtier refuse tout niveau trop proche du prix. A 0 sur ce
        # compte, mais d'autres imposent 20 a 50 points — un TP de 46
        # points passerait alors tout juste, ou pas du tout.
        mini = self.spec.trade_stops_level * self.spec.point
        posees = [x for x in (dist_tp, dist_sl) if x > 0]
        if mini > 0 and posees and min(posees) < mini:
            log.warning("SL/TP a %.2f USD sous le minimum du courtier "
                        "(%.2f USD) - ordre rejete avant envoi",
                        min(posees), mini)
            return None

        trade = Trade(position_id=0, sens=sens, lot=lot, prix_entree=prix,
                      tp=tp, sl=sl, spread_entree=spread,
                      cout_theorique=cout, ouvert_le=time.time(),
                      ouvert_le_serveur=t.time, prix_demande=prix)

        if cfg.DRY_RUN:
            log.info("[DRY_RUN] %s %g lot a %.2f  TP %.2f  SL %.2f "
                     "(spread %.2f)", sens, lot, prix, tp, sl, spread)
            return None

        requete = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": self.symbole,
            "volume": lot,
            "type": type_ordre,
            "price": prix,
            "sl": sl,
            "tp": tp,
            "deviation": cfg.DEVIATION_POINTS,
            "magic": self.magic,
            "comment": "banc XAU",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": self.remplissage,
        }

        res = mt5.order_send(requete)
        if res is None:
            code, message = mt5.last_error()
            log.error("order_send muet : %s (code %s)", message, code)
            return None
        if res.retcode not in RETCODES_OK:
            log.error("Ordre refuse : %s (code %s)", res.comment, res.retcode)
            return None

        trade.prix_entree = res.price or prix
        trade.lot = res.volume or lot
        trade.position_id = self._position_du_deal(res)

        self._recentrer_niveaux(trade, dist_tp, dist_sl)

        self._ouverts[trade.position_id] = trade
        log.info("%s %g lot a %.2f  TP %.2f  SL %.2f  spread %.2f  "
                 "glissement %+.2f  position %s",
                 sens, trade.lot, trade.prix_entree, trade.tp, trade.sl,
                 spread, trade.glissement, trade.position_id)
        return trade

    def _recentrer_niveaux(self, trade: Trade, dist_tp: float, dist_sl: float):
        """
        Replace le TP et le SL autour du prix reellement obtenu.

        Les niveaux partent avec l'ordre, calcules sur le prix d'avant
        execution : la position est protegee des le premier tick, ce qui
        n'est pas negociable. Mais si le glissement les a decentres, les
        distances ne valent plus ce qui etait voulu.

        La premiere seance en a donne un cas net : un glissement de
        1,63 USD a laisse un stop a 0,69 USD du prix au lieu de 2,32.
        Le trade a perdu 5,91 EUR au lieu des ~19,88 attendus - une
        bonne surprise cette fois, mais le meme decentrage dans l'autre
        sens aurait triple le risque sans que rien ne le signale.
        """
        posees = [x for x in (dist_tp, dist_sl) if x > 0]
        if not posees:
            return                      # aucun niveau a recentrer

        ecart = abs(trade.prix_entree - trade.prix_demande)
        if ecart < min(posees) * 0.05:
            return                      # decentrage negligeable

        d = self.spec.digits
        if trade.sens == "LONG":
            tp = round(trade.prix_entree + dist_tp, d) if dist_tp > 0 else 0.0
            sl = round(trade.prix_entree - dist_sl, d) if dist_sl > 0 else 0.0
        else:
            tp = round(trade.prix_entree - dist_tp, d) if dist_tp > 0 else 0.0
            sl = round(trade.prix_entree + dist_sl, d) if dist_sl > 0 else 0.0

        res = mt5.order_send({
            "action": mt5.TRADE_ACTION_SLTP,
            "symbol": self.symbole,
            "position": trade.position_id,
            "sl": sl,
            "tp": tp,
        })
        if res is None or res.retcode not in RETCODES_OK:
            detail = res.comment if res else mt5.last_error()
            log.warning("Recentrage des niveaux refuse (%s) - la position "
                        "garde son TP/SL d'origine", detail)
            return

        log.info("Niveaux recentres apres un glissement de %.2f USD : "
                 "TP %.2f -> %.2f, SL %.2f -> %.2f",
                 ecart, trade.tp, tp, trade.sl, sl)
        trade.tp, trade.sl = tp, sl

    @staticmethod
    def _position_du_deal(res) -> int:
        """
        Retrouve l'identifiant de position derriere l'execution.

        order_send renvoie un numero de transaction, pas de position.
        Les deux different des qu'un ordre est execute en plusieurs fois.
        """
        if res.deal:
            deals = mt5.history_deals_get(ticket=res.deal)
            if deals:
                return deals[0].position_id
        return res.order

    def positions(self) -> list:
        """Positions ouvertes par ce bot, reconnues au numero magique."""
        toutes = mt5.positions_get(symbol=self.symbole) or []
        return [p for p in toutes if p.magic == self.magic]

    def positions_etrangeres(self) -> list:
        """
        Positions du compte que le bot n'a pas ouvertes.

        Le bot n'y touche jamais, mais elles consomment de la marge et
        pesent sur les capitaux propres. Les compter au demarrage evite
        deux confusions : un manque de marge inexplique, et un resultat
        de seance attribue au bot alors qu'il vient d'ailleurs.
        """
        toutes = mt5.positions_get() or []
        return [p for p in toutes if p.magic != self.magic]

    def fermer_position(self, position, motif: str = "manuel") -> bool:
        """Solde une position par l'ordre inverse."""
        if cfg.DRY_RUN:
            return True

        t = self.tick()
        if not t:
            return False

        if position.type == mt5.POSITION_TYPE_BUY:
            type_ordre, prix = mt5.ORDER_TYPE_SELL, t.bid
        else:
            type_ordre, prix = mt5.ORDER_TYPE_BUY, t.ask

        requete = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": self.symbole,
            "volume": position.volume,
            "type": type_ordre,
            "position": position.ticket,
            "price": round(prix, self.spec.digits),
            "deviation": cfg.DEVIATION_POINTS,
            "magic": self.magic,
            "comment": motif[:31],
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": self.remplissage,
        }

        res = mt5.order_send(requete)
        if res is None or res.retcode not in RETCODES_OK:
            detail = res.comment if res else mt5.last_error()
            log.error("Cloture refusee (position %s) : %s",
                      position.ticket, detail)
            return False

        log.info("Position %s fermee a %.2f (%s)",
                 position.ticket, res.price, motif)
        return True

    # ------------------------------------------------------------------
    # Rapprochement des positions closes
    # ------------------------------------------------------------------

    def recolter_fermees(self) -> list[Trade]:
        """
        Detecte les positions parties depuis le dernier passage.

        Le serveur ferme lui-meme sur TP ou SL, sans prevenir le bot :
        une position simplement disparue de la liste des ouvertes est
        une position close. Son resultat reel se lit dans l'historique
        des transactions, commission et swap compris — c'est la seule
        source qui inclut ce que le courtier a vraiment preleve.
        """
        if cfg.DRY_RUN or not self._ouverts:
            return []

        vivantes = {p.ticket for p in self.positions()}
        # positions_get indexe par ticket de position, qui vaut
        # l'identifiant de position pour une position simple.
        partis = [pid for pid in self._ouverts if pid not in vivantes]

        recoltes = []
        for pid in partis:
            trade = self._ouverts.pop(pid)
            self._completer_depuis_historique(trade)
            if self.archiver_auto:
                self._archiver(trade)
            recoltes.append(trade)
        return recoltes

    def _completer_depuis_historique(self, trade: Trade):
        deals = mt5.history_deals_get(position=trade.position_id)
        if not deals:
            log.warning("Position %s introuvable dans l'historique",
                        trade.position_id)
            trade.motif = "inconnu"
            trade.ferme_le = time.time()
            return

        pnl = commission = swap = 0.0
        sortie = 0.0
        horodatage = 0.0
        deal_sortie = None
        for d in deals:
            pnl += d.profit + d.commission + d.swap + d.fee
            commission += d.commission
            swap += d.swap
            if d.entry == mt5.DEAL_ENTRY_OUT:
                sortie = d.price
                horodatage = d.time
                deal_sortie = d

        trade.pnl = pnl
        trade.commission = commission
        trade.swap = swap
        trade.prix_sortie = sortie
        trade.ferme_le = horodatage or time.time()

        # Le motif se determine APRES le calcul du resultat : son dernier
        # recours compare trade.pnl a zero, et la version precedente
        # l'appelait pendant la boucle, quand pnl valait encore 0. La
        # cloture manuelle de fin de seance etait donc etiquetee "SL"
        # alors qu'elle rapportait +1,03 EUR.
        if deal_sortie is not None:
            trade.motif = self._motif(deal_sortie, trade)

    @staticmethod
    def _motif(deal, trade: Trade) -> str:
        """
        Devine ce qui a ferme la position.

        MT5 expose la raison sur la transaction, mais pas toujours le
        detail TP contre SL : on recoupe avec le prix de sortie.
        """
        raison = getattr(deal, "reason", None)
        if raison == mt5.DEAL_REASON_TP:
            return "TP"
        if raison == mt5.DEAL_REASON_SL:
            return "SL"
        if raison == mt5.DEAL_REASON_SO:
            return "appel de marge"
        if deal.comment:
            bas = deal.comment.lower()
            if "tp" in bas:
                return "TP"
            if "sl" in bas:
                return "SL"
            if "expire" in bas or "swap" in bas or "circuit" in bas:
                return deal.comment
        return "TP" if trade.pnl > 0 else "SL"

    # ------------------------------------------------------------------
    # Journal
    # ------------------------------------------------------------------

    COLONNES = [
        "horodatage", "sens", "lot", "prix_entree", "prix_sortie",
        "tp", "sl", "spread_entree", "cout_theorique", "glissement",
        "duree_s", "pnl", "commission", "swap", "motif", "position",
    ]

    def _archiver(self, trade: Trade):
        cfg.DOSSIER_LOGS.mkdir(parents=True, exist_ok=True)
        neuf = not cfg.FICHIER_TRADES.exists()
        with cfg.FICHIER_TRADES.open("a", newline="", encoding="utf-8") as f:
            ecrivain = csv.writer(f, delimiter=";")
            if neuf:
                ecrivain.writerow(self.COLONNES)
            ecrivain.writerow([
                datetime.fromtimestamp(trade.ferme_le).isoformat(timespec="seconds"),
                trade.sens,
                f"{trade.lot:g}",
                f"{trade.prix_entree:.2f}",
                f"{trade.prix_sortie:.2f}",
                f"{trade.tp:.2f}",
                f"{trade.sl:.2f}",
                f"{trade.spread_entree:.3f}",
                f"{trade.cout_theorique:.3f}",
                f"{trade.glissement:.3f}",
                f"{trade.duree_s:.0f}",
                f"{trade.pnl:.2f}",
                f"{trade.commission:.2f}",
                f"{trade.swap:.2f}",
                trade.motif,
                trade.position_id,
            ])
