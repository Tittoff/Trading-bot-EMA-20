# OKX EMA Bot

Bot de trading Python pour contrats perpétuels OKX (swap).

## Stratégie

- **Achat (ouverture d'un long)** quand le prix de clôture passe **au-dessus** de son EMA 20 (par défaut, bougies journalières).
- **Vente (fermeture du long)** quand le prix repasse **en dessous** de l'EMA.

Les signaux sont calculés uniquement sur des **bougies clôturées** (pas de repaint), et l'état de position est lu directement sur le compte OKX, ce qui rend le bot robuste aux redémarrages.

## Configuration

1. Copier `.env.example` vers `.env` et remplir les clés.
2. Pour le mode démo (recommandé au début) : créer des clés API sur OKX dans **Demo Trading > API** (les clés réelles ne fonctionnent pas en démo), garder `OKX_SIMULATED=true`.
3. Pour passer en réel : clés API réelles avec les permissions **Trade**, et `OKX_SIMULATED=false`. Ne jamais committer le fichier `.env`.

Paramètres principaux :

| Variable | Défaut | Description |
|---|---|---|
| `OKX_INST_ID` | `BTC-USDT-SWAP` | Instrument perpétuel |
| `OKX_BAR` | `1D` | Unité de temps des bougies |
| `EMA_PERIOD` | `20` | Période de l'EMA |
| `SIZE_USDT` | `100` | Notionnel d'entrée en USDT |
| `LEVERAGE` | `1` | Levier (1 = sans levier, recommandé) |
| `TD_MODE` | `cross` | Marge croisée (`cross`) ou isolée (`isolated`) |
| `POSITION_MODE` | `long_short` | `long_short` (hedge) ou `net` (one-way) |
| `CHECK_INTERVAL` | `300` | Secondes entre deux vérifications |

## Utilisation

```bash
pip install -r requirements.txt
python bot.py
```

## Tests

```bash
python -m unittest discover -s tests -v
```

## Avertissement

Le trading de produits à effet de levier comporte un risque de perte totale du capital. Testez toujours en mode démo, utilisez un levier de 1 et une taille adaptée à votre capital. Ce code est fourni à titre éducatif, sans garantie de performance.
