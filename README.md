# OKX EMA Bot

Bot de trading Python pour contrats perpétuels OKX (swap).

## Stratégie (validée par backtest, voir `backtest.py`)

- **Long** quand le prix de clôture passe **au-dessus** de son EMA 20 (bougies journalières `1Dutc`, clôture à 00:00 UTC).
- **Short** quand le prix repasse **en dessous** de l'EMA (retournement complet de position à chaque croisement, `ALLOW_SHORT=true`).
- **Intérêts composés** : le notionnel est recalculé à chaque entrée sur le solde courant (marge isolée de 50 % × levier 2 = 100 % de l'equity du moment).

Référence backtest BTC (composé, frais taker 0,05 %/side, 2019→2026) : long & short ×11,9 (drawdown −59 %) contre ×9,0 en long only (−46 %). Le short aide en bear market, mais double l'exposition : drawdown plus profond.

Les signaux sont calculés uniquement sur des **bougies clôturées** (pas de repaint), et l'état de position est lu directement sur le compte OKX, ce qui rend le bot robuste aux redémarrages.

Exécution : le signal est évalué à la clôture du jour, l'ordre passe à l'open suivant (ordre au marché).

## Gestion du risque (marge isolée)

- `SIZE_MODE=margin_pct` : à chaque entrée, le bot alloue `MARGIN_PCT` % du solde disponible comme **marge isolée**, multipliée par `LEVERAGE` pour former le notionnel.
- En marge isolée, la perte maximale par trade est la marge engagée : avec `MARGIN_PCT=50` et `LEVERAGE=2` (défauts), notionnel = 100 % du solde, liquidation vers −49,5 % (quasi jamais atteinte en 1D) et perte maximale limitée à ~50 % du solde.
- `TD_MODE=isolated` protège le reste du compte ; en `cross`, la totalité du solde sert de garantie (déconseillé).

## Planification : un lancement par jour

Le signal ne change qu'à la clôture de la bougie journalière, donc le bot n'a pas besoin de tourner 24h/24. Le mode par défaut `RUN_MODE=once` fait un cycle de décision puis se termine — il est conçu pour un cron lancé **à 00:01 UTC** (juste après la clôture de la bougie `1Dutc`) :

```cron
1 0 * * * cd /chemin/vers/okx-ema-bot && /usr/bin/python3 bot.py >> bot.log 2>&1
```

Relancer le bot deux fois le même jour est sans danger : les décisions dépendent de la dernière bougie clôturée et de la position réelle lue sur OKX, jamais d'un état interne.

## Configuration

1. Copier `.env.example` vers `.env` et remplir les clés.
2. Pour le mode démo (recommandé au début) : créer des clés API sur OKX dans **Demo Trading > API** (les clés réelles ne fonctionnent pas en démo), garder `OKX_SIMULATED=true`.
3. Pour passer en réel : clés API réelles avec les permissions **Trade**, et `OKX_SIMULATED=false`. Ne jamais committer le fichier `.env`.

Paramètres principaux :

| Variable | Défaut | Description |
|---|---|---|
| `OKX_INST_ID` | `BTC-USDT-SWAP` | Instrument perpétuel |
| `OKX_BAR` | `1Dutc` | Unité de temps (1Dutc = clôture 00:00 UTC) |
| `EMA_PERIOD` | `20` | Période de l'EMA |
| `SIZE_MODE` | `margin_pct` | `margin_pct` (% du solde en marge) ou `fixed_usdt` |
| `MARGIN_PCT` | `50` | Marge isolée, % du solde disponible |
| `SIZE_USDT` | `100` | Notionnel (si `SIZE_MODE=fixed_usdt`) |
| `LEVERAGE` | `2` | Levier (notionnel = marge × levier) |
| `TD_MODE` | `isolated` | Marge isolée (recommandé) ou croisée (`cross`) |
| `POSITION_MODE` | `long_short` | `long_short` (hedge) ou `net` (one-way) |
| `RUN_MODE` | `once` | `once` (pour cron) ou `loop` (24h/24) |
| `CHECK_INTERVAL` | `300` | Secondes entre deux vérifications (mode `loop`) |

## Utilisation

```bash
pip install -r requirements.txt
python bot.py              # un cycle de décision (mode par défaut, pour cron)
RUN_MODE=loop python bot.py  # ou en continu
```

## Backtest

```bash
python backtest.py BTC-USDT-SWAP 1Dutc 20                  # simple/dual EMA, equity additive
python backtest.py BTC-USDT-SWAP 1Dutc 20 --compound=2,0.5 # compose, levier 2x, marge 50 %, liquidations simulees
```

Le mode `--compound` replique le sizing du bot (notionnel = marge x levier sur l'equity courante, marge isolee, liquidations detectees sur les lows/highs et les gaps).

## Tests

```bash
python -m unittest discover -s tests -v
```

## Avertissement

Le trading de produits à effet de levier comporte un risque de perte totale du capital. Testez toujours en mode démo, utilisez un levier de 1 et une taille adaptée à votre capital. Ce code est fourni à titre éducatif, sans garantie de performance.
