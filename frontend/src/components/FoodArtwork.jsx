import { UtensilsCrossed } from "lucide-react";

const palettes = [
  "from-[#ffdfc8] via-[#f6a66f] to-[#ee7048]",
  "from-[#f9e9bd] via-[#ecbd6d] to-[#d7783f]",
  "from-[#ddedce] via-[#9fbd83] to-[#65885d]",
  "from-[#f5d6d1] via-[#e69a81] to-[#bc5e4d]",
];

function paletteFor(value = "") {
  return value.split("").reduce((sum, character) => sum + character.charCodeAt(0), 0) % palettes.length;
}

export function FoodArtwork({ name = "Twiggy Kitchen", compact = false }) {
  const palette = palettes[paletteFor(name)];
  return (
    <div
      aria-label={`${name} image placeholder`}
      className={`food-art relative overflow-hidden bg-gradient-to-br ${palette} ${compact ? "food-art-compact" : ""}`}
      role="img"
    >
      <span className="food-art-glow" />
      <span className="food-art-plate">
        <span className="food-art-center">
          <UtensilsCrossed aria-hidden="true" className="text-twiggy-600/75" size={compact ? 24 : 32} />
        </span>
      </span>
      <span aria-hidden="true" className="food-art-spark food-art-spark-one">✦</span>
      <span aria-hidden="true" className="food-art-spark food-art-spark-two">✦</span>
    </div>
  );
}
