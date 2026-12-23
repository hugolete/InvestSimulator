// The backend answers in French. Known messages are translated here; anything else passes through.
const EXACT: Record<string, string> = {
  'Fonds insuffisants pour acheter': 'Insufficient funds to buy.',
  'Fonds insuffisants pour vendre': 'Insufficient funds to sell.',
  "Cet utilisateur ne possède pas l'asset a vendre": "You don't own this asset.",
  'Vous ne possédez pas cet actif': "You don't own this asset.",
  'Utilisateur ou asset inexistant': 'Unknown profile or asset.',
  'Monnaie inexistante': 'Currency not found.',
  'Un profil avec ce nom existe déjà': 'A profile with this name already exists.',
  'Le nom du profil ne peut pas être vide': "The profile name can't be empty.",
  'Profil introuvable': 'Profile not found.',
  'Utilisateur non trouvé': 'Profile not found.',
  'Asset non trouvé': 'Asset not found.',
  'Asset introuvable': 'Asset not found.',
  'Ordre introuvable': 'Order not found.',
  "Type d'ordre invalide": 'Invalid order type.',
  'Prix actuel indisponible': 'The current price is unavailable.',
  "Aucune taxe à régler : rien n'est dû": 'Nothing to settle.',
  'Le montant doit être strictement positif': 'The amount must be greater than 0.',
  'Le montant dû a changé depuis son affichage': 'The amount owed has changed.',
  'Taux EUR/USD indisponible, règlement refusé : réessayer plus tard':
    'The EUR/USD rate is unavailable. Try again later.',
  'Aucune donnée trouvée': 'No price data found.',
  'Erreur : le portfolio est vide': 'This portfolio is empty.',
  'Monnaie USD absente de la base': 'The server has no USD currency in its database.',
};

const PATTERNS: [RegExp, (match: RegExpMatchArray) => string][] = [
  [/^Impossible de récupérer le prix pour (.+)$/, (m) => `Couldn't get the price of ${m[1]}.`],
  [
    /^Quantité supérieure à vos avoirs \((.+) disponibles\)$/,
    (m) => `You only hold ${m[1]} of this asset.`,
  ],
  [/^Montant supérieur au solde \((.+) EUR\)$/, (m) => `The maximum is €${m[1]}.`],
  [
    /^Taux EUR\/USD indisponible, trade refusé/,
    () => 'The EUR/USD rate is unavailable: trade refused. Try again later.',
  ],
  [
    / invalide : doit être un nombre strictement positif$/,
    () => 'The amount must be greater than 0.',
  ],
  [/^Pourcentage invalide/, () => 'The percentage must be between 0 and 100.'],
  [/^Lots fiscaux manquants/, () => 'Tax lots are missing on the server: sale refused.'],
  [
    /^insufficient cash: (.+) needed, (.+) available$/,
    (m) => `Insufficient cash: ${m[1]} needed, ${m[2]} available.`,
  ],
];

export function translateError(message: string): string {
  if (EXACT[message]) return EXACT[message];

  for (const [pattern, format] of PATTERNS) {
    const match = message.match(pattern);
    if (match) return format(match);
  }

  return message;
}
