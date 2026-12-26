import { useEffect, useRef, useState } from "react";
import { FeedPick } from "../api";
import { getDishImage } from "../utils/foodImages";

export interface PosterSlide {
  id: string;
  tag: string;
  title: string;
  subtitle: string;
  ctaLabel: string;
  image: string;
  dishId?: string;
  cuisineFilter?: string;
  price?: number;
  etaMinutes?: number;
}

interface FeaturedCarouselProps {
  slides: PosterSlide[];
  onSelectDish: (dishId: string, restaurantName: string) => void;
  onSelectCuisine: (cuisine: string) => void;
}

export function buildPosterSlides(popularPicks: FeedPick[], timeSlotLabel: string): PosterSlide[] {
  const dishSlides: PosterSlide[] = popularPicks.slice(0, 3).map((p, idx) => ({
    id: `pick-${p.dish_id}`,
    tag: idx === 0 ? timeSlotLabel : `${p.cuisine} · ★ ${p.rating.toFixed(1)}`,
    title: p.name,
    subtitle: `${p.restaurant_name} · Arrives in ${p.eta_minutes} min`,
    ctaLabel: `Order · ₹${p.price}`,
    image: getDishImage(p.name, p.cuisine),
    dishId: p.dish_id,
    price: p.price,
    etaMinutes: p.eta_minutes,
  }));

  const curated: PosterSlide[] = [
    {
      id: "cuisine-biryani",
      tag: "Chef Spotlight",
      title: "Hyderabadi & Dum Biryanis",
      subtitle: "Verified vegetarian, egg & non-veg options filtered to your profile",
      ctaLabel: "Explore Biryani",
      image: "/dishes/biryani.jpg",
      cuisineFilter: "Biryani",
    },
    {
      id: "cuisine-south",
      tag: "Breakfast & Tiffin",
      title: "Crisp Dosas & Fresh Idlis",
      subtitle: "Quick prep kitchens with 20–30 min delivery near you",
      ctaLabel: "Explore South Indian",
      image: "/dishes/masala-dosa.jpg",
      cuisineFilter: "South Indian",
    },
  ];

  return [...dishSlides, ...curated];
}

export function FeaturedCarousel({ slides, onSelectDish, onSelectCuisine }: FeaturedCarouselProps) {
  const [index, setIndex] = useState(0);
  const [paused, setPaused] = useState(false);
  const trackRef = useRef<HTMLDivElement>(null);
  const touchStartX = useRef<number | null>(null);

  const count = slides.length;

  useEffect(() => {
    if (count <= 1 || paused) return;
    if (typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      return;
    }
    const id = window.setInterval(() => {
      setIndex((prev) => (prev + 1) % count);
    }, 4500);
    return () => window.clearInterval(id);
  }, [count, paused]);

  useEffect(() => {
    const el = trackRef.current;
    if (!el || count === 0) return;
    const child = el.children[index] as HTMLElement | undefined;
    if (child) {
      el.scrollTo({ left: child.offsetLeft, behavior: "smooth" });
    }
  }, [index, count]);

  if (count === 0) return null;

  function go(delta: number) {
    setIndex((prev) => (prev + delta + count) % count);
  }

  return (
    <section
      className="carousel-wrap"
      aria-label="Featured dishes and cuisines"
      onMouseEnter={() => setPaused(true)}
      onMouseLeave={() => setPaused(false)}
      onFocusCapture={() => setPaused(true)}
      onBlurCapture={() => setPaused(false)}
      onKeyDown={(e) => {
        if (e.key === "ArrowLeft") {
          e.preventDefault();
          go(-1);
        } else if (e.key === "ArrowRight") {
          e.preventDefault();
          go(1);
        }
      }}
    >
      <div className="carousel-head">
        <h2>Featured food &amp; highlights</h2>
        <div className="carousel-controls">
          <button type="button" className="carousel-arrow" aria-label="Previous poster" onClick={() => go(-1)}>
            ‹
          </button>
          <button type="button" className="carousel-arrow" aria-label="Next poster" onClick={() => go(1)}>
            ›
          </button>
        </div>
      </div>

      <div
        ref={trackRef}
        className="carousel-track"
        tabIndex={0}
        onTouchStart={(e) => {
          touchStartX.current = e.touches[0]?.clientX ?? null;
          setPaused(true);
        }}
        onTouchEnd={(e) => {
          const endX = e.changedTouches[0]?.clientX ?? null;
          if (touchStartX.current !== null && endX !== null) {
            const diff = touchStartX.current - endX;
            if (Math.abs(diff) > 36) go(diff > 0 ? 1 : -1);
          }
          touchStartX.current = null;
          setPaused(false);
        }}
      >
        {slides.map((s) => (
          <article key={s.id} className="poster-card">
            <img
              src={s.image}
              alt={s.title}
              loading="lazy"
              onError={(e) => {
                (e.currentTarget as HTMLImageElement).src = "/dishes/biryani.jpg";
              }}
            />
            <div className="poster-scrim" />
            <div className="poster-content">
              <span className="poster-tag">{s.tag}</span>
              <h3>{s.title}</h3>
              <p>{s.subtitle}</p>
              <button
                type="button"
                className="poster-cta"
                onClick={() => {
                  if (s.dishId) onSelectDish(s.dishId, s.subtitle.split(" · ")[0] || "Featured");
                  else if (s.cuisineFilter) onSelectCuisine(s.cuisineFilter);
                }}
              >
                {s.ctaLabel}
              </button>
            </div>
          </article>
        ))}
      </div>

      <div className="carousel-dots" role="tablist" aria-label="Carousel slides">
        {slides.map((s, i) => (
          <button
            key={s.id}
            type="button"
            role="tab"
            aria-selected={i === index}
            aria-label={`Slide ${i + 1}: ${s.title}`}
            className={`carousel-dot ${i === index ? "active" : ""}`}
            onClick={() => setIndex(i)}
          />
        ))}
      </div>
    </section>
  );
}
