import { fixedPrice, formatPrice } from "../format";

test("un prix sous 1 $ garde 4 à 6 décimales", () => {
    expect(fixedPrice(0.1312)).toBe("0.1312");
    expect(fixedPrice(0.000012345)).toBe("0.000012");
    expect(fixedPrice(-0.0013)).toBe("-0.0013");
    expect(fixedPrice(0.5)).toBe("0.5000");
});

test("à partir de 1 $ (et pour zéro), 2 décimales comme avant", () => {
    expect(fixedPrice(1234.5)).toBe("1234.50");
    expect(fixedPrice(1)).toBe("1.00");
    expect(fixedPrice(0)).toBe("0.00");
    expect(formatPrice(1234.5)).toBe((1234.5).toLocaleString(undefined, { minimumFractionDigits: 2 }));
});
