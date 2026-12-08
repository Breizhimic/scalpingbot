"""
Verifie que tout est en place avant de lancer le banc d'essai.

    python check_banc.py

Ne passe aucun ordre, ne modifie rien. Repond a une seule question :
si je lance xau_banc.py maintenant, est-ce qu'il pourra travailler ?

Le piege le plus frequent est le bouton AutoTrading du terminal. Laisse
sur off, MT5 rejette chaque ordre avec le code 10027, sans que le bot
puisse deviner pourquoi. C'est un clic dans l'interface : aucun script
ne peut l'actionner a ta place.
"""

import sys

try:
    import MetaTrader5 as mt5
except ImportError:
    print("Le paquet MetaTrader5 n'est pas installe.")
    print("    pip install -r requirements.txt")
    sys.exit(1)

import xau_config as cfg


def _debit_ticks(nom: str, duree: float = 8.0) -> float:
    """
    Ticks par seconde sur le symbole, mesures en direct.

    Le seul indicateur fiable de l'activite du marche. symbol_info_tick
    renvoie toujours un prix - le dernier connu - meme quand plus rien
    ne cote depuis une heure.
    """
    import time
    dernier, ticks = None, 0
    fin = time.time() + duree
    while time.time() < fin:
        t = mt5.symbol_info_tick(nom)
        if t and t.time_msc != dernier:
            ticks += 1
            dernier = t.time_msc
        time.sleep(0.05)
    return ticks / duree


class Bilan:
    def __init__(self):
        self.tout_va_bien = True
        self.a_faire = []

    def ligne(self, nom, etat, detail="", remede=""):
        if not etat:
            self.tout_va_bien = False
            if remede:
                self.a_faire.append(remede)
        marque = "OK " if etat else "NON"
        print(f"  [{marque}] {nom:<34}{detail}")


def main():
    print("=" * 72)
    print("  PREREQUIS DU BANC D'ESSAI XAUUSD")
    print("=" * 72)
    print()

    if not mt5.initialize():
        code, message = mt5.last_error()
        print(f"  [NON] Terminal MT5 injoignable : {message} (code {code})")
        print()
        print("  Ouvrir MetaTrader 5, puis Fichier > Se connecter a un compte.")
        return 1

    b = Bilan()
    t = mt5.terminal_info()
    c = mt5.account_info()

    b.ligne("Terminal joignable", t is not None)
    b.ligne("Compte connecte", c is not None,
            f"{c.login} chez {c.company}" if c else "",
            "Se connecter a un compte dans MT5")

    if c is None:
        mt5.shutdown()
        return 1

    genre = {0: "DEMO", 1: "CONCOURS", 2: "REEL"}.get(c.trade_mode, "?")
    b.ligne("Compte de type DEMO", c.trade_mode == 0, genre,
            "Basculer sur un compte demo")
    b.ligne("Flux de cotations actif", bool(t and t.connected), "",
            "Verifier la connexion reseau du terminal")
    b.ligne("Bouton AutoTrading active", bool(t and t.trade_allowed),
            "" if (t and t.trade_allowed) else "<-- A ACTIVER DANS MT5",
            "Cliquer sur AutoTrading dans la barre d'outils de MetaTrader 5")
    b.ligne("Trading autorise par le courtier", bool(c.trade_allowed))
    b.ligne("Conseillers experts autorises", bool(c.trade_expert))

    # Le symbole doit exister et etre cotable.
    from xau_broker import BrokerMT5, ErreurBroker
    nom = None
    try:
        courtier = BrokerMT5()
        courtier._resoudre_symbole()
        nom = courtier.symbole
        tick = mt5.symbol_info_tick(nom)
        b.ligne("Symbole or trouve", True, nom)
        b.ligne("Cotation disponible", bool(tick and tick.ask > 0),
                f"{tick.ask:.2f} USD" if tick and tick.ask else "marche ferme ?",
                "Attendre l'ouverture du marche (dimanche 23h - vendredi 22h)")

        # Une cotation existe meme quand plus rien ne bouge : c'est le
        # dernier prix connu. Seul le debit de ticks dit si le marche
        # vit. L'or observe une coupure quotidienne vers 23h-00h, et un
        # banc lance a ce moment-la n'ouvre rien ou mesure du vide.
        debit = _debit_ticks(nom)
        b.ligne("Marche actif", debit >= 1.0,
                f"{debit:.1f} tick/s"
                + ("" if debit >= 1.0 else "  <-- marche fige"),
                "Attendre une seance active : Londres des 9h, ou le "
                "chevauchement Londres/New York de 14h a 18h")
    except ErreurBroker as e:
        b.ligne("Symbole or trouve", False, str(e)[:40])

    etrangeres = [p for p in (mt5.positions_get() or []) if p.magic != cfg.MAGIC]

    print()
    print(f"  Capitaux propres            {c.equity:,.2f} {c.currency}")
    print(f"  Positions hors bot          {len(etrangeres)}"
          f"   (intouchees, numero magique different)")

    print()
    print("  Reglages du banc")
    print(f"    DRY_RUN                   {cfg.DRY_RUN}"
          f"{'   <-- aucun ordre ne partira' if cfg.DRY_RUN else '   <-- LE BOT PASSERA DE VRAIS ORDRES'}")
    print(f"    Compte reel autorise      {cfg.AUTORISER_COMPTE_REEL}")
    print(f"    Risque par trade          {cfg.RISQUE_PAR_TRADE_PCT:.2%}"
          f"  plafonne a {cfg.LOT_MAX:g} lot")
    print(f"    TP = SL                   {cfg.MULTIPLE_COUT:g} x le cout mesure"
          f"   (reussite requise "
          f"{(cfg.MULTIPLE_COUT + 1) / (2 * cfg.MULTIPLE_COUT):.1%})")
    print(f"    Cadence                   {cfg.CADENCE_ENTREE_S:.0f} s")
    print(f"    Quota journalier          {cfg.TRADES_MAX_JOUR} trades")
    print(f"    Coupe-circuit             {cfg.PERTE_MAX_JOUR_PCT:.0%}"
          f" des capitaux, sur les seules positions du bot")
    print(f"    Plage horaire             {cfg.HEURE_DEBUT}h - {cfg.HEURE_FIN}h")

    print()
    if b.tout_va_bien:
        print("  TOUT EST PRET.")
        print()
        print("    python xau_banc.py --duree 3600")
    else:
        print("  IL RESTE A FAIRE :")
        for r in b.a_faire:
            print(f"    - {r}")

    print()
    mt5.shutdown()
    return 0 if b.tout_va_bien else 1


if __name__ == "__main__":
    sys.exit(main())
