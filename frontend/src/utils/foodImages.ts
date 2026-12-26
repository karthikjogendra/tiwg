const ALLERGEN_LABELS: Record<string, string> = {
  peanut: "Peanuts",
  tree_nut: "Tree nuts",
  dairy: "Dairy",
  gluten: "Gluten",
  soy: "Soy",
  egg: "Egg",
  shellfish: "Shellfish",
  fish: "Fish",
  sesame: "Sesame",
};

export function formatAllergenLabel(raw: string): string {
  const key = raw.trim().toLowerCase();
  return ALLERGEN_LABELS[key] || key.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

export function formatAllergenList(items: string[]): string {
  return items.map(formatAllergenLabel).join(", ");
}

export function cuisineToSlug(cuisine: string): string {
  return cuisine.toLowerCase().replace(/\s+/g, "-");
}

export function getDishImage(dishName: string, cuisine = ""): string {
  const n = dishName.toLowerCase();
  if (n.includes("rasmalai")) return "/dishes/rasmalai.jpg";
  if (n.includes("gulab jamun") || n.includes("brownie") || n.includes("custard")) return "/dishes/gulab-jamun.jpg";
  if (n.includes("idli")) return "/dishes/idli-sambar.jpg";
  if (n.includes("vada") && !n.includes("pav")) return "/dishes/medu-vada.jpg";
  if (n.includes("dosa") || n.includes("upma") || n.includes("lemon rice")) return "/dishes/masala-dosa.jpg";
  if (n.includes("pav bhaji") || n.includes("vada pav") || n.includes("dabeli")) return "/dishes/pav-bhaji.jpg";
  if (n.includes("pani puri") || n.includes("bhel")) return "/dishes/pani-puri.jpg";
  if (n.includes("chaat") || n.includes("sprouts")) return "/dishes/chaat.jpg";
  if (n.includes("biryani")) return "/dishes/biryani.jpg";
  if (n.includes("chole")) return "/dishes/chole-bhature.jpg";
  if (n.includes("paneer") || n.includes("butter chicken") || n.includes("dal") || n.includes("paratha") || n.includes("rogan")) {
    return "/dishes/paneer-butter-masala.jpg";
  }
  if (n.includes("noodle") || n.includes("manchurian") || n.includes("fried rice") || n.includes("kung pao") || n.includes("chilli")) {
    return "/dishes/hakka-noodles.jpg";
  }
  if (n.includes("salad") || n.includes("khichdi") || n.includes("bowl")) return "/dishes/quinoa-salad.jpg";
  if (n.includes("fish") || n.includes("crab") || n.includes("prawn")) return "/dishes/fish-fry.jpg";

  const slug = cuisineToSlug(cuisine);
  return slug ? `/cuisines/${slug}.jpg` : "/dishes/biryani.jpg";
}

export function getRestaurantCover(cuisine: string, matchingDishes?: { name: string }[]): string {
  if (matchingDishes && matchingDishes.length > 0) {
    return getDishImage(matchingDishes[0].name, cuisine);
  }
  const slug = cuisineToSlug(cuisine);
  return slug ? `/cuisines/${slug}.jpg` : "/dishes/biryani.jpg";
}
