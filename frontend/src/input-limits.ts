// The runtime broker measures credentials in UTF-8 bytes, not JS characters.
const utf8 = new TextEncoder();
export const byteLength = (text: string) => utf8.encode(text).length;
export const secretTooLong = (text: string) => byteLength(text) > 4096;
export const secretLimitMessage = "Значение не должно превышать 4096 байт.";
