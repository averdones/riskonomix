/**
 * Original pixel-art sprites for the run-progress cat. One character is one
 * pixel; "." is transparent and "_" erases what is underneath. Frames are composed from these layers.
 */

export const WIDTH = 40;
export const HEIGHT = 28;

export const PALETTE: Record<string, string> = {
  O: "#3b2622", // outline
  F: "#ee9a4d", // fur
  S: "#c86f34", // fur shade / tabby stripes
  L: "#fde3b6", // light fur
  P: "#f08ea0", // pink
  n: "#c4566c", // nose
  E: "#2b1c1c", // eyes
  W: "#ffffff",
  M: "#d9e0ea", // head mirror
  m: "#7b8698", // mirror rim
  B: "#4f6d8f", // head band
  G: "#a3acb8", // metal
  g: "#5f6775", // dark metal
  D: "#1d2a2f", // screen
  c: "#7ee08a", // screen text
  l: "#cfe7ff", // light box
  h: "#f4fbff", // light box, glowing
  N: "#22324f", // X-ray film
  w: "#e6f1ff", // bone
  v: "#5c7196", // bone, out of focus
  k: "#8a9bb0", // paper lines
  r: "#9a6a3e", // clipboard
  Y: "#ffd25a", // gold
  y: "#c98b1e", // gold edge
  x: "#3fae5a", // tick
  b: "#69b7ff", // sweat drop
  z: "#a7b3c6", // sleep letters
};

/** Sitting cat, 20 × 25, placed at CAT_X, CAT_Y. */
export const CAT_X = 16;
export const CAT_Y = 3;
export const CAT = [
  "..OO............OO..",
  "..OPO..........OPO..",
  ".OFPFO........OFPFO.",
  ".OFFFFOOOOOOOOFFFFO.",
  ".OFFFFFFFFFFFFFFFFO.",
  "OFFFFFFFFFFFFFFFFFFO",
  "OFFFFFFFFFFFFFFFFFFO",
  "OFSSFFFFFFFFFFFFSSFO",
  "OFFFFFFFFFFFFFFFFFFO",
  "OFFFFEWFFFFFFEWFFFFO",
  "OFFFFEEFFFFFFEEFFFFO",
  "OFFPPFFFLnnLFFFPPFFO",
  "OFFFFFFLLOOLLFFFFFFO",
  "OFFFFFFLOLLOLFFFFFSO",
  ".OFFFFFFFFFFFFFFSSO.",
  "..OOSFFFFFFFFFFSOO..",
  "...OFFFLLLLLLFFFO...",
  "..OFFFLLLLLLLLFFFO..",
  "..OSFLLLLLLLLLLFSO..",
  "..OFFLLLLLLLLLLFSO..",
  "..OSFLLLLLLLLLLSSO..",
  "..OFFFLLLLLLLLFSSO..",
  "..OFFFFFFFFFFFFSSO..",
  "..OFLLLOFFFFOLLLSO..",
  "...OOOOOOOOOOOOOO...",
];

/** Overlays in cat coordinates. */
export const BAND = { x: 1, y: 5, sprite: ["BBBBBBBBBBBBBBBBBB"] };
export const MIRROR = { x: 8, y: 3, sprite: [".mm.", "mWMm", "mMMm", ".mm."] };

export const EYES = {
  x: 4,
  y: 9,
  open: ["FEWFFFFFFEWF", "FEEFFFFFFEEF"],
  left: ["EWFFFFFFEWFF", "EEFFFFFFEEFF"],
  closed: ["FFFFFFFFFFFF", "FOOFFFFFFOOF"],
  happy: ["FOOFFFFFFOOF", "OFFOFFFFOFFO"],
  worried: ["OFFFFFFFFFFO", "FEEFFFFFFEEF"],
};

export const MOUTH = {
  x: 7,
  y: 12,
  smile: ["LLOOLL", "LOLLOL"],
  sad: ["LLOOLL", "LLLLLL"],
};

/** Tail, attached to the cat's right side (cat coordinates). */
export const TAIL = {
  x: 16,
  y: 14,
  up: [
    "...OO..",
    "..OFFO.",
    "..OFSO.",
    "...OFO.",
    "...OFO.",
    "..OFFO.",
    "OOFFO..",
    "FFSO...",
    "OOO....",
  ],
  swish: [
    ".......",
    "....OO.",
    "...OFFO",
    "...OFSO",
    "..OFFO.",
    "..OFO..",
    "OOFFO..",
    "FFSO...",
    "OOO....",
  ],
  down: [
    ".......",
    ".......",
    ".......",
    ".......",
    ".......",
    ".......",
    ".......",
    "FOOOOO.",
    "FFFFSSO",
    "OOOOOO.",
  ],
};

/** A raised front paw, and fur to hide the matching foot. */
export const PAW = [".OOO.....", "OLLLOOOOO", "OLLLFFFFF", ".OOOOOOOO"];
export const HIDE_FOOT = { x: 4, y: 23, sprite: ["FFF"] };

const FISH = {
  blurry: ["NvvNvvvvvNv", "vvvvvvvvvvv", "NvvNvvvvvNv"],
  dim: ["NvvNvNvNvNv", "vNvvvvvvvvN", "NvvNvNvNvNv"],
  sharp: ["NwwNwNwNwNw", "wNwwwwwwwwN", "NwwNwNwNwNw"],
};
const lightBox = (fish: string[]) => [
  "GGGGGGGGGGGGGGG",
  "GlllllllllllllG",
  "GlNNNNNNNNNNNlG",
  "GlNNNNNNNNNNNlG",
  ...fish.map((row) => `Gl${row}lG`),
  "GlNNNNNNNNNNNlG",
  "GlNNNNNNNNNNNlG",
  "GlllllllllllllG",
  "GGGGGGGGGGGGGGG",
  "......gGg......",
  "......gGg......",
  "......gGg......",
  "......gGg......",
  "......gGg......",
  "......gGg......",
  "......gGg......",
  "......gGg......",
  "...ggggggggg...",
];
/** The X-ray coming into focus while the cat turns the knob. */
export const LIGHT_BOX = {
  blurry: lightBox(FISH.blurry),
  dim: lightBox(FISH.dim),
  sharp: lightBox(FISH.sharp),
};
/** Status lamp above the box: off while tuning, green once in focus. */
export const LAMP = {
  off: [".gg.", "gDDg", ".gg."],
  on: [".gg.", "gxxg", ".gg."],
};
/** Knob, with its pointer at four positions. */
export const KNOB = [
  [".gWg.", "gGGGg", "gGGGg", ".ggg."],
  [".ggg.", "gGGGW", "gGGGg", ".ggg."],
  [".ggg.", "gGGGg", "gGGGW", ".ggg."],
  [".ggg.", "gGGGg", "gGGGg", ".gWg."],
];

const screen = (lines: string[]) => [
  "gggggggggggggg",
  "gDDDDDDDDDDDDg",
  ...lines.map((line) => `gD${line}Dg`),
  "gDDDDDDDDDDDDg",
  "gggggggggggggg",
  ".....gGGg.....",
  "....gggggg....",
];
const CODE = [
  "ccccDcccDD",
  "DDDDDDDDDD",
  "cccDDccccD",
  "DDDDDDDDDD",
  "ccDccccDDD",
  "DDDDDDDDDD",
  "cccccDccDD",
];
export const MONITOR = [0, 2, 4, 6].map((shift) =>
  screen([...CODE, ...CODE].slice(shift, shift + 5)),
);
export const KEYBOARD = [".gggggggggggg.", "gGgGgGgGgGgGgg", "gggggggggggggg"];
export const TYPING_PAW = ["OOO", "OLO"];

export const COIN_STACK = [
  ".yyyyyy.",
  "yYYYYYYy",
  "yyyyyyyy",
  "yYYYYYYy",
  "yyyyyyyy",
  "yYYYYYYy",
  ".yyyyyy.",
];
export const COIN = [".yyy.", "yYYYy", "yYyYy", "yYYYy", ".yyy."];
export const COIN_EDGE = ["y", "Y", "Y", "Y", "y"];

export const STAR = ["..Y..", "..Y..", "YYWYY", "..Y..", "..Y.."];
export const TWINKLE = [".Y.", "YWY", ".Y."];
export const DROP = [".b.", "bbb", "bWb", ".b."];
export const Z = ["zzzzz", "...z.", "..z..", ".z...", "zzzzz"];

/** Curled up asleep, 26 × 14, head resting on its paws. */
export const CURLED_X = 9;
export const CURLED_Y = 13;
export const CURLED = [
  "...............OO....OO...",
  "..............OPFO..OFPO..",
  "........OOOOOOFFFFFFFFFFO.",
  "......OOFFFFFFFFFFFFFFFFFO",
  ".....OFFFSSFFFFFFFFFFFFFFO",
  "....OFFFFFFFSSFFFFFFFFFFFO",
  "...OFFSSFFFFFFFFOOFFFOOFFO",
  "..OFFFFFFFFFFFFPFFFnFFPFFO",
  "..OFFFFFFFFFFFFFFLLLLFFFO.",
  ".OFFSSFFFFFFFFFFOLLLLLLO..",
  ".OFFFFFFFFFFFFFFFOOOOOOO..",
  ".OFFFFFFFFFFFFFFFFFFFFO...",
  "OFFSSFFSSFFFFFOOOOOOOO....",
  ".OOOOOOOOOOOOO............",
];
export const CURLED_MIRROR = { x: 18, y: 2, sprite: ["mm", "mM"] };
/** The right ear twitching, in curled coordinates. */
export const EAR_TWITCH = { x: 20, y: 0, sprite: ["._OO"] };
