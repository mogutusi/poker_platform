'use client'

import { cn } from '@/lib/utils'
import { Card } from '@/types/poker'
import { Club, Diamond, Heart, Spade } from 'lucide-react'
import { useState } from 'react'

const sizeClasses = {
  sm: 'h-14 w-10',
  md: 'h-20 w-14',
  lg: 'h-24 w-16',
}

const SUIT_LETTER: Record<Card['suit'], string> = {
  hearts: 'h',
  diamonds: 'd',
  spades: 's',
  clubs: 'c',
}

/** Filename for one card: rank + suit letter, e.g. Ah, 10s, Kd. Back = back.png */
function getCardFilename(card: Card): string {
  return `${card.rank}${SUIT_LETTER[card.suit]}.png`
}

// 这副牌的三张红桃人头牌在人物框里印了方块。用与牌图相同的
// 缩放坐标系绘制两个花色标记，牌背不渲染任何牌面信息。
const heartCourt = {
  J: { box: '0 0 303 455', x: 83, y: 93, oppositeX: 213, oppositeY: 363 },
  Q: { box: '0 0 303 461', x: 84, y: 96, oppositeX: 214, oppositeY: 365 },
  K: { box: '0 0 302 459', x: 85, y: 94, oppositeX: 217, oppositeY: 364 },
}

function HeartPip({ transform }: { transform: string }) {
  return (
    <g transform={transform}>
      <path fill="white" d="M0 -42 L29 0 0 42 -29 0Z" />
      <path fill="#ce2625" d="M0 28 C-5 18 -26 6 -26 -9 C-26 -26 -8 -31 0 -16 C8 -31 26 -26 26 -9 C26 6 5 18 0 28Z" />
    </g>
  )
}

// 10s.png 左上角漏印花色。按原图坐标只取右下角的小黑桃，绕牌心旋转半圈。
function TenSpadesPip({ src, aspect }: { src: string; aspect: string }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 299 460"
      preserveAspectRatio={aspect}
      className="pointer-events-none absolute inset-0 h-full w-full"
    >
      <g transform="rotate(180 149.5 230)">
        <svg x="250" y="332" width="35" height="44" overflow="hidden">
          <image href={src} x="-250" y="-332" width="299" height="460" />
        </svg>
      </g>
    </svg>
  )
}

const CARDS_BASE = '/cards'

const SUIT_ICON = { hearts: Heart, diamonds: Diamond, clubs: Club, spades: Spade }

// 自己的底牌下半部分会被座位遮住，点数与花色都放在上半部。
function FacePlaceholder({ card }: { card: Card }) {
  const Suit = SUIT_ICON[card.suit]
  const red = card.suit === 'hearts' || card.suit === 'diamonds'
  return (
    <svg
      data-card-placeholder
      aria-hidden="true"
      viewBox="0 0 40 56"
      preserveAspectRatio="xMidYMin meet"
      className={cn('pointer-events-none absolute inset-0 h-full w-full bg-white', red ? 'text-[#c61d29]' : 'text-[#13151a]')}
      fill="currentColor"
    >
      <text x="11" y="19" textAnchor="middle" fontFamily="Arial, sans-serif" fontWeight="bold" fontSize={card.rank === '10' ? 16 : 21}>
        {card.rank}
      </text>
      <Suit x="22" y="5" width="15" height="15" fill="currentColor" strokeWidth={1} />
      <Suit x="8" y="26" width="24" height="24" fill="currentColor" strokeWidth={1} />
    </svg>
  )
}

/** 座位小牌只画一组居中的点数和花色，缩放时四角仍留白。 */
function SmallFace({ card }: { card: Card }) {
  const Suit = SUIT_ICON[card.suit]
  const red = card.suit === 'hearts' || card.suit === 'diamonds'
  return (
    <svg
      data-card-face
      role="img"
      aria-label={`${card.rank} of ${card.suit}`}
      viewBox="0 0 40 56"
      className={cn('h-full w-full', red ? 'text-[#c61d29]' : 'text-[#13151a]')}
      fill="currentColor"
    >
      <text x="20" y="26" textAnchor="middle" fontFamily="Arial, sans-serif" fontWeight="bold" fontSize={card.rank === '10' ? 24 : 27}>
        {card.rank}
      </text>
      <Suit x="9" y="30" width="22" height="22" fill="currentColor" strokeWidth={1} />
    </svg>
  )
}

interface PokerCardProps {
  card: Card
  /** 扣牌只渲染牌背。摊牌或主动亮牌时由牌桌逐张决定是否公开。 */
  isHidden?: boolean
  /** 牌面尺寸档位。 */
  size?: 'sm' | 'md' | 'lg'
  /** 公共牌留出完整四角，印花补丁跟随同一套缩放。 */
  fit?: 'cover' | 'contain'
  className?: string
  /** Inline style, e.g. the --dx offset the flop slide animation starts from. */
  style?: React.CSSProperties
}

function PrintedFace({ card, fit, src }: Pick<PokerCardProps, 'card' | 'fit'> & { src: string }) {
  const [loaded, setLoaded] = useState(false)
  const aspect = fit === 'contain' ? 'xMidYMid meet' : 'xMidYMid slice'
  const face = card.suit === 'hearts' && (card.rank === 'J' || card.rank === 'Q' || card.rank === 'K')
    ? heartCourt[card.rank] : null

  return (
    <>
      <img
        data-card-face
        src={src}
        alt={`${card.rank} of ${card.suit}`}
        onLoad={() => setLoaded(true)}
        onError={() => setLoaded(false)}
        className={cn('h-full w-full object-center', fit === 'contain' ? 'object-contain' : 'object-cover')}
      />
      {card.rank === '10' && card.suit === 'spades' && <TenSpadesPip src={src} aspect={aspect} />}
      {face && (
        <svg
          aria-hidden="true"
          viewBox={face.box}
          preserveAspectRatio={aspect}
          className="pointer-events-none absolute inset-0 h-full w-full"
        >
          <HeartPip transform={`translate(${face.x} ${face.y})`} />
          <HeartPip transform={`translate(${face.oppositeX} ${face.oppositeY}) rotate(180)`} />
        </svg>
      )}
      {!loaded && <FacePlaceholder card={card} />}
    </>
  )
}

export default function PokerCard({ card, isHidden = false, size = 'md', fit = 'cover', className, style }: PokerCardProps) {
  const src = isHidden ? `${CARDS_BASE}/back.png` : `${CARDS_BASE}/${getCardFilename(card)}`
  return (
    <div
      className={cn(
        'relative overflow-hidden rounded-[10px] border border-white/90 bg-white shadow-lg transition-all duration-200 hover:shadow-xl hover:scale-[1.02]',
        sizeClasses[size],
        className
      )}
      style={style}
    >
      {isHidden ? (
        <img src={src} alt="Card back" className={cn('h-full w-full object-center', fit === 'contain' ? 'object-contain' : 'object-cover')} />
      ) : size === 'sm' ? (
        <SmallFace card={card} />
      ) : (
        <PrintedFace key={src} src={src} card={card} fit={fit} />
      )}
    </div>
  )
}
