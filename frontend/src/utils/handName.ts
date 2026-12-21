// 牌型名称中文化(0117):服务器给的是英文(「Ten high straight」「Pair of Nines」),界面上显示中文
// (「十高顺子」「一对9」)。只是换个说法,不改内容;认不出的原样返回。

const RANK: Record<string, string> = {
  Ace: "A", Aces: "A",
  King: "K", Kings: "K",
  Queen: "Q", Queens: "Q",
  Jack: "J", Jacks: "J",
  Ten: "十", Tens: "十",
  Nine: "9", Nines: "9",
  Eight: "8", Eights: "8",
  Seven: "7", Sevens: "7",
  Six: "6", Sixes: "6",
  Five: "5", Fives: "5",
  Four: "4", Fours: "4",
  Three: "3", Threes: "3",
  Deuce: "2", Deuces: "2", Two: "2", Twos: "2",
}

const r = (word: string) => RANK[word] ?? word

export function zhHandName(name: string): string {
  let m: RegExpMatchArray | null
  if (name === "Royal flush") return "皇家同花顺"
  if ((m = name.match(/^(\w+) high straight flush$/))) return `${r(m[1])}高同花顺`
  if ((m = name.match(/^Four of a kind, (\w+)$/))) return `四条${r(m[1])}`
  if ((m = name.match(/^(\w+) full of (\w+)$/))) return `葫芦 ${r(m[1])}带${r(m[2])}`
  if ((m = name.match(/^(\w+) high flush$/))) return `${r(m[1])}高同花`
  if ((m = name.match(/^(\w+) high straight$/))) return `${r(m[1])}高顺子`
  if ((m = name.match(/^Three of a kind, (\w+)$/))) return `三条${r(m[1])}`
  if ((m = name.match(/^Two pair, (\w+) and (\w+)$/))) return `两对 ${r(m[1])}和${r(m[2])}`
  if ((m = name.match(/^Pair of (\w+)$/))) return `一对${r(m[1])}`
  if ((m = name.match(/^(\w+) high$/))) return `${r(m[1])}高`
  return name
}
