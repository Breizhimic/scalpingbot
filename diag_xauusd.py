"""
Faisabilite d'un scalping XAUUSD sur MetaTrader 5.

    python diag_xauusd.py

Repond a la seule question qui conditionne tout le reste : avec le
spread reel de ce courtier, un take profit de 0,01 % rapporte-t-il plus
que ce qu'il coute ?

C'est la meme question que diag_frais.py pose pour les actions chez
IBKR, ou la reponse fut non pendant longtemps sans que rien ne le
signale. Ici le piege est identique mais plus serre : sur l'or, le
spread se compte dans la meme unite que l'objectif de gain.

Le script ne passe aucun ordre. Il lit le terminal MT5 en local,
echantillonne le spread en direct, et calcule le taux de reussite
minimal qu'il faudrait atteindre pour ne pas perdre d'argent.
"""

import statistics
import sys
import time
from datetime import datetime

try:
    import MetaTrader5 as mt5
except ImportError:
    print("Le paquet MetaTrader5 n'est pas installe.")
    print("    pip install MetaTrader5")
    sys.exit(1)


# Noms sous lesquels les courtiers publient l'or. Aucune norme : le
# suffixe encode le type de compte (.m = micro, .raw = ECN, etc.).
NOMS_OR = [
    "XAUUSD", "XAUUSD.m", "XAUUSDm", "XAUUSD.raw", "XAUUSD_raw",
    "XAUUSD.a", "XAUUSD.i", "XAUUSD+", "XAUUSD#", "XAUUSDx",
    "GOLD", "GOLD.m", "GOLDm", "Gold", "XAUUSD.pro", "XAUUSD.ecn",
]

# Objectifs testes, en pourcentage du prix. 0,01 % est la demande
# initiale ; les autres servent d'echelle de comparaison.
OBJECTIFS = [0.0001, 0.0002, 0.0005, 0.001, 0.002, 0.005]

DUREE_ECHANTILLON = 20      # secondes d'observation du spread
COMMISSION_LOT_AR = 0.0     # USD par lot aller-retour, voir note finale


def titre(t):
    print("\n" + t)
    print("-" * 76)


# ==========================================================================
# Connexion
# ==========================================================================

def connexion():
    """
    Ouvre le lien avec le terminal MT5 local.

    initialize() demarre le terminal s'il est ferme, mais ne peut pas
    se connecter a la place de l'utilisateur : le compte doit avoir ete
    ouvert au moins une fois a la main dans MetaTrader.
    """
    if not mt5.initialize():
        code, message = mt5.last_error()
        print("Connexion au terminal impossible : {} (code {})".format(message, code))
        print()
        print("  1. Ouvrir MetaTrader 5")
        print("  2. Fichier > Se connecter a un compte de trading")
        print("  3. Laisser le terminal ouvert, puis relancer ce script")
        return False
    return True


def etat_compte():
    titre("1. Compte et terminal")

    terminal = mt5.terminal_info()
    compte = mt5.account_info()

    if compte is None:
        print("  Aucun compte connecte dans le terminal.")
        print("  Le reste des mesures est impossible sans cotations.")
        return None

    genres = {0: "DEMO", 1: "CONCOURS", 2: "REEL"}
    genre = genres.get(compte.trade_mode, "?")

    print(f"  Courtier            {compte.company}")
    print(f"  Serveur             {compte.server}")
    print(f"  Compte              {compte.login}   type {genre}")
    print(f"  Solde               {compte.balance:,.2f} {compte.currency}")
    print(f"  Capitaux propres    {compte.equity:,.2f} {compte.currency}")
    print(f"  Levier              1:{compte.leverage}")

    if terminal:
        lien = "connecte" if terminal.connected else "DECONNECTE"
        auto = "autorise" if terminal.trade_allowed else "BLOQUE"
        experts = "autorises" if compte.trade_expert else "BLOQUES"
        print(f"  Flux de cotations   {lien}")
        print(f"  Trading automatique {auto}   (bouton AutoTrading)")
        print(f"  Conseillers experts {experts}")

    if genre == "REEL":
        print()
        print("  ATTENTION : compte reel. Tout ordre engagerait de l'argent.")

    return compte


# ==========================================================================
# Conversion prix -> argent
# ==========================================================================

def valeur_par_lot(nom, prix, mouvement=1.0):
    """
    Ce que rapporte un mouvement de `mouvement` USD sur 1 lot, dans la
    devise du compte.

    On interroge le serveur plutot que de deriver la valeur du couple
    (trade_tick_size, trade_tick_value), qui est la methode repandue.
    Sur ce flux, tick_value annonce 0,10 alors que le serveur calcule
    85,69 EUR pour le meme mouvement : tick_value n'y est pas converti
    dans la devise du depot. Une taille de lot calculee dessus serait
    huit fois trop grosse, et rien dans les logs ne le signalerait.

    order_calc_profit applique la conversion USD -> devise du compte
    telle que le courtier la facturera reellement.
    """
    v = mt5.order_calc_profit(mt5.ORDER_TYPE_BUY, nom, 1.0,
                              prix, prix + mouvement)
    if v is not None:
        return v

    # Repli si le serveur ne repond pas : contrat x mouvement, sans
    # conversion de devise. Approximation signalee a l'appelant.
    s = mt5.symbol_info(nom)
    return s.trade_contract_size * mouvement if s else 0.0


# ==========================================================================
# Le symbole
# ==========================================================================

def trouver_or():
    """Retrouve le nom de l'or chez ce courtier, quel que soit son suffixe."""
    for nom in NOMS_OR:
        if mt5.symbol_info(nom) is not None:
            mt5.symbol_select(nom, True)
            return nom

    # Aucun nom connu : on balaie le catalogue complet.
    tous = mt5.symbols_get()
    if tous:
        candidats = [s.name for s in tous if "XAU" in s.name.upper()]
        if candidats:
            print(f"  Nom non standard. Candidats trouves : {candidats}")
            mt5.symbol_select(candidats[0], True)
            return candidats[0]
    return None


def fiche_symbole(nom):
    titre(f"2. Specifications du contrat - {nom}")

    s = mt5.symbol_info(nom)
    if s is None:
        print("  Symbole introuvable.")
        return None

    compte = mt5.account_info()
    devise = compte.currency if compte else "?"
    tick = mt5.symbol_info_tick(nom)
    prix = tick.ask if tick and tick.ask > 0 else s.ask

    valeur_1usd = valeur_par_lot(nom, prix)
    # Ce que la methode repandue aurait donne, pour comparaison.
    derive = s.trade_tick_value / s.trade_tick_size if s.trade_tick_size else 0

    print(f"  Description         {s.description}")
    print(f"  Taille du contrat   {s.trade_contract_size:g} onces / lot")
    print(f"  Decimales           {s.digits}   (1 point = {s.point:g} USD)")
    print(f"  Cotation en         {s.currency_profit}"
          f"   compte en {devise}")
    print(f"  Mouvement de 1 USD  vaut {valeur_1usd:.2f} {devise} / lot"
          f"   (source : serveur)")

    # Ecart revelateur d'un tick_value non converti dans la devise du
    # depot. Le signaler ici evite de le decouvrir sur une position
    # huit fois trop grosse.
    if derive and abs(derive - valeur_1usd) / valeur_1usd > 0.05:
        print()
        print(f"  [PIEGE] trade_tick_value donnerait {derive:.2f} au lieu de"
              f" {valeur_1usd:.2f},")
        print(f"          soit un facteur {valeur_1usd / derive:.1f}. Ce champ"
              f" n'est pas converti")
        print(f"          en {devise} sur ce flux. Toute taille de lot calculee"
              f" dessus")
        print(f"          serait {valeur_1usd / derive:.1f} fois trop grosse."
              f" Le bot utilise")
        print(f"          order_calc_profit, qui interroge le serveur.")
    print()
    print(f"  Volume minimum      {s.volume_min:g} lot")
    print(f"  Pas de volume       {s.volume_step:g} lot")
    print(f"  Volume maximum      {s.volume_max:g} lots")
    print()

    # Le verrou le plus souvent ignore : en dessous de cette distance,
    # le courtier refuse purement et simplement le stop ou la limite.
    dist_min = s.trade_stops_level * s.point
    print(f"  Distance minimale SL/TP   {s.trade_stops_level} points"
          f" = {dist_min:.2f} USD")
    if s.trade_freeze_level:
        print(f"  Zone de gel               {s.trade_freeze_level} points")

    print(f"  Swap overnight      long {s.swap_long:g} / short {s.swap_short:g}")

    return s


# ==========================================================================
# Le spread reel
# ==========================================================================

def mesurer_spread(nom, duree=DUREE_ECHANTILLON):
    titre(f"3. Spread reel mesure sur {duree} secondes")

    s = mt5.symbol_info(nom)
    releves = []
    dernier = None
    fin = time.time() + duree

    print(f"  Echantillonnage en cours ({datetime.now():%H:%M:%S})...",
          end="", flush=True)
    while time.time() < fin:
        tick = mt5.symbol_info_tick(nom)
        if tick and tick.time_msc != dernier and tick.ask > 0:
            releves.append(tick.ask - tick.bid)
            dernier = tick.time_msc
        time.sleep(0.05)
    print(" termine.")

    if not releves:
        print()
        print("  Aucun tick recu. Marche probablement ferme.")
        print("  L'or se traite du dimanche 23h au vendredi 22h (heure de Paris),")
        print("  avec une coupure quotidienne d'une heure vers 23h.")
        # Repli sur le spread declare par le courtier, faute de mieux.
        if s and s.spread:
            declare = s.spread * s.point
            print(f"  Spread affiche par le courtier : {declare:.2f} USD")
            return declare, declare, declare, 0
        return None, None, None, 0

    bas = min(releves)
    median = statistics.median(releves)
    haut = max(releves)

    print(f"  Ticks recus         {len(releves)}"
          f"   ({len(releves)/duree:.1f} par seconde)")
    print(f"  Spread minimum      {bas:.2f} USD   ({bas / s.point:.0f} points)")
    print(f"  Spread median       {median:.2f} USD   ({median / s.point:.0f} points)")
    print(f"  Spread maximum      {haut:.2f} USD   ({haut / s.point:.0f} points)")
    print()
    print("  Mesure prise a un instant donne. Le spread de l'or double ou")
    print("  triple a l'ouverture asiatique, en fin de seance americaine,")
    print("  et sur les publications macro. Le maximum ci-dessus n'est")
    print("  pas le pire cas.")

    return bas, median, haut, len(releves)


# ==========================================================================
# La volatilite, autre moitie de la question
# ==========================================================================

def volatilite(nom, objectif_usd):
    titre("4. Amplitude d'une minute")

    barres = mt5.copy_rates_from_pos(nom, mt5.TIMEFRAME_M1, 0, 240)
    if barres is None or len(barres) == 0:
        print("  Historique M1 indisponible.")
        return None

    amplitudes = [float(b["high"] - b["low"]) for b in barres]
    moyenne = statistics.mean(amplitudes)
    med = statistics.median(amplitudes)
    depassent = sum(1 for a in amplitudes if a >= objectif_usd)

    print(f"  Sur les {len(barres)} dernieres minutes cotees :\n")
    print(f"  Amplitude moyenne   {moyenne:.2f} USD")
    print(f"  Amplitude mediane   {med:.2f} USD")
    print(f"  Minutes dont l'amplitude depasse l'objectif de"
          f" {objectif_usd:.2f} USD :")
    print(f"                      {depassent}/{len(barres)}"
          f" ({depassent/len(barres):.0%})")
    print()

    if med > objectif_usd * 2:
        print(f"  L'objectif tient {med / objectif_usd:.1f} fois dans")
        print("  l'amplitude d'une minute mediane. Autrement dit, le TP et le")
        print("  SL sont tous deux a portee du bruit d'une seule minute :")
        print("  lequel se declenche en premier ne depend pas de la direction")
        print("  du marche mais du chemin emprunte. C'est un tirage a pile ou")
        print("  face, auquel on retranche le spread a chaque tour.")

    return med


# ==========================================================================
# Le verdict
# ==========================================================================

def rentabilite(prix, spread_median, symbole):
    titre("5. Rentabilite selon l'objectif")

    # La commission est un montant par lot ; ramenee a l'once, elle
    # s'exprime dans la meme unite que le spread et que l'objectif.
    comm_usd = (COMMISSION_LOT_AR / symbole.trade_contract_size
                if symbole.trade_contract_size else 0)
    cout = spread_median + comm_usd

    print(f"  Prix de reference   {prix:.2f} USD")
    print(f"  Cout aller-retour   {cout:.2f} USD"
          f"   (spread {spread_median:.2f} + commission {comm_usd:.2f})")
    print()
    print("  Hypothese : TP et SL a egale distance du prix d'entree.")
    print("  Le cout est paye dans les deux cas - il ampute le gain et")
    print("  aggrave la perte, ce qui deforme le rapport deux fois.\n")

    print(f"  {'Objectif':>10}{'Distance':>11}{'Gain net':>12}"
          f"{'Perte nette':>14}{'Reussite mini':>16}")
    print("  " + "-" * 62)

    seuil_demande = None
    for pct in OBJECTIFS:
        d = prix * pct
        gain = d - cout
        perte = d + cout
        # Taux de reussite au point mort : p*gain = (1-p)*perte
        if gain > 0:
            seuil = perte / (gain + perte)
            txt_seuil = f"{seuil:>15.1%}"
        else:
            seuil = None
            txt_seuil = f"{'impossible':>15}"

        marque = "  <-- demande" if abs(pct - 0.0001) < 1e-9 else ""
        if marque:
            seuil_demande = seuil
        print(f"  {pct:>9.2%}{d:>10.2f}U{gain:>11.2f}U{perte:>13.2f}U"
              f"{txt_seuil}{marque}")

    print()
    print("  'Reussite mini' = part de trades gagnants necessaire pour")
    print("  finir a l'equilibre, avant meme le moindre glissement.")

    return seuil_demande, cout


def verdict(symbole, prix, cout, seuil_demande):
    titre("6. Verdict sur 0,01 %")

    objectif = prix * 0.0001
    dist_min = symbole.trade_stops_level * symbole.point
    compte = mt5.account_info()
    devise = compte.currency if compte else "?"
    valeur_1usd = valeur_par_lot(symbole.name, prix)

    print(f"  Objectif 0,01 %     {objectif:.2f} USD"
          f" = {objectif / symbole.point:.0f} points")
    print(f"  soit, sur 1 lot,    {objectif * valeur_1usd:.2f} {devise}"
          f" de gain brut")
    print(f"  et, sur 0,01 lot,   {objectif * valeur_1usd * 0.01:.2f} {devise}")
    print()

    bloquant = []

    if dist_min > 0 and objectif < dist_min:
        print(f"  [BLOQUANT] Le courtier refuse tout SL/TP a moins de"
              f" {dist_min:.2f} USD du")
        print(f"             prix. Un ordre a {objectif:.2f} USD serait rejete")
        print(f"             avec l'erreur 10016 (Invalid stops).")
        bloquant.append("distance minimale")
        print()

    if cout >= objectif:
        print(f"  [BLOQUANT] Le cout aller-retour ({cout:.2f} USD) depasse")
        print(f"             l'objectif ({objectif:.2f} USD). Un trade gagnant")
        print(f"             perd de l'argent - exactement le piege documente")
        print(f"             en section 3.6 de PROJET.md, en plus serre.")
        bloquant.append("cout superieur au gain")
        print()
    elif seuil_demande and seuil_demande > 0.75:
        print(f"  [REDHIBITOIRE] Il faudrait gagner {seuil_demande:.0%} des")
        print(f"                 trades pour rentrer dans ses frais. Aucune")
        print(f"                 strategie de scalping publiee ne tient un tel")
        print(f"                 taux sur la duree, glissement compris.")
        bloquant.append("taux de reussite hors d'atteinte")
        print()

    if not bloquant:
        print("  Aucun blocage mecanique detecte. Reste a verifier que la")
        print("  strategie d'entree fait mieux que le hasard (section 4).")
    else:
        print("  Le seuil viable se lit dans le tableau de la section 5 :")
        print("  la premiere ligne dont le taux de reussite requis descend")
        print("  sous 60 % environ.")

    return bloquant


# ==========================================================================

def main():
    print("=" * 76)
    print("  FAISABILITE - SCALPING XAUUSD SUR METATRADER 5")
    print("=" * 76)

    if not connexion():
        return 1

    try:
        compte = etat_compte()
        if compte is None:
            return 1

        nom = trouver_or()
        if nom is None:
            print("\n  Aucun symbole or trouve chez ce courtier.")
            print("  Verifier dans MT5 : Affichage > Symboles > Metaux.")
            return 1

        symbole = fiche_symbole(nom)
        if symbole is None:
            return 1

        tick = mt5.symbol_info_tick(nom)
        prix = tick.ask if tick and tick.ask > 0 else symbole.ask
        if not prix:
            barres = mt5.copy_rates_from_pos(nom, mt5.TIMEFRAME_M1, 0, 1)
            if barres is not None and len(barres):
                prix = float(barres[0]["close"])
        if not prix:
            print("\n  Aucun prix disponible.")
            return 1

        _, spread_median, _, _ = mesurer_spread(nom)
        if spread_median is None:
            return 1

        volatilite(nom, prix * 0.0001)
        seuil, cout = rentabilite(prix, spread_median, symbole)
        verdict(symbole, prix, cout, seuil)

        titre("Note")
        print("  La commission est prise a"
              f" {COMMISSION_LOT_AR:.2f} USD par lot aller-retour.")
        print("  MT5 ne l'expose pas : elle n'apparait qu'apres execution.")
        print("  Sur un compte ECN elle vaut 6 a 7 USD - corriger la")
        print("  constante COMMISSION_LOT_AR en haut du fichier et relancer.")
        print()

    finally:
        mt5.shutdown()

    return 0


if __name__ == "__main__":
    sys.exit(main())
