// Prix d'une unité. Sous 1 $, 4 à 6 décimales : sinon 0,1312 $ et 0,1299 $ s'affichent pareil.
// Les montants (valeurs, totaux, plus-values) restent à 2 décimales.
const digits = (value) => value !== 0 && Math.abs(value) < 1
    ? { minimumFractionDigits: 4, maximumFractionDigits: 6 }
    : { minimumFractionDigits: 2, maximumFractionDigits: 2 };

// Avec les séparateurs de la langue du navigateur
export const formatPrice = (value) => Number(value).toLocaleString(undefined, digits(Number(value)));

// Sans séparateur de milliers, comme toFixed(2)
export const fixedPrice = (value) =>
    Number(value).toLocaleString("en-US", { ...digits(Number(value)), useGrouping: false });
