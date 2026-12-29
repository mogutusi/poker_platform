// ⚠️ GENERATED — DO NOT EDIT BY HAND.
// Source of truth: service/app/wire/{server,client}.py (Pydantic).
// Regenerate: cd service && python scripts/gen_wire_ts.py
// Drift is guarded by tests/wire/test_codegen_uptodate.py (pytest goes red on stale output).

// ── enums ──

export type CardSuit = "h" | "d" | "c" | "s";

export type CardRank = "2" | "3" | "4" | "5" | "6" | "7" | "8" | "9" | "T" | "J" | "Q" | "K" | "A";

export type PlayerStatus = "active" | "folded" | "allin";

export type HandStatus = "pre_flop" | "flop" | "turn" | "river" | "showdown" | "ending";

export type PlayerActionType = "fold" | "bet" | "check";

export type UserStatus = "watching" | "offline" | "sitting_in" | "ready_to_play" | "sitting_out" | "playing";

export type RoomStatus = "pending_start" | "hand_started";

export type ErrorCode = "CHIP_REQUEST_PENDING" | "WITHDRAWAL_ACTIVE" | "INTERNAL" | "NO_SUCH_ROOM" | "ROOM_FULL" | "ALREADY_IN_ROOM" | "NOT_IN_ROOM" | "NOT_ROOM_HOST" | "HOST_UNAVAILABLE" | "TABLE_PAUSED" | "STALE_CONFIG" | "SEAT_TAKEN" | "NOT_YOUR_SEAT" | "INVALID_STATUS_TRANSITION" | "INSUFFICIENT_POINTS" | "NO_RIT_VOTE" | "NOT_ADMIN" | "INVALID_AMOUNT" | "NO_SUCH_PLAYER" | "NO_SUCH_REQUEST" | "NOTHING_TO_SHOW" | "NO_RABBIT" | "TABLE_CLOSED" | "INVALID_BUY_IN" | "INVALID_SMALL_BLIND" | "HAND_IN_PROGRESS" | "NO_HAND" | "NOT_YOUR_TURN" | "STALE_TURN" | "STALE_STACK" | "ILLEGAL_ACTION" | "NOT_ENOUGH_PLAYERS" | "NOT_READY" | "NO_VOTE_IN_PROGRESS" | "NOT_A_VOTER" | "CANNOT_OPEN_VOTE" | "INVALID_MESSAGE" | "MESSAGE_TOO_LONG" | "RATE_LIMITED" | "CANNOT_DM_SELF";

// ── value objects ──

export interface Card {
  rank: CardRank;
  suit: CardSuit;
}

export interface PlayerView {
  seat_position: number;
  nickname: string;
  points: number;
  bet_amount: number;
  status: PlayerStatus;
}

export interface ShowdownReveal {
  seat_position: number;
  nickname: string;
  hole_cards: [Card, Card];
  best_cards?: Card[];
  hand_name?: string;
  best_cards2?: Card[];
  hand_name2?: string;
}

export interface NickAmount {
  nickname: string;
  amount: number;
}

export interface SeatStack {
  seat_position: number;
  nickname: string;
  points: number;
}

export interface SeatView {
  seat_position: number;
  nickname: string;
  status: UserStatus;
  points: number;
  new_here: boolean;
}

export interface FreeEntryVoteView {
  candidates: string[];
  voters: string[];
  approvals: string[];
}

export interface RitView {
  players: string[];
  agreed: string[];
  timeout_s: number;
}

// ── server → client messages ──

export interface HandStarted {
  type: "hand_started";
  hand_id?: string | null;
  turn_id: string | null;
  hand_seq: number;
  button_position: number;
  small_blind: number;
  big_blind: number;
  players: PlayerView[];
  acting_position: number | null;
  pot: number;
  last_bet: number;
  min_raise_to: number;
}

export interface HoleCards {
  type: "hole_cards";
  cards: [Card, Card];
}

export interface HandStatusChanged {
  type: "hand_status_changed";
  status: HandStatus;
  board: Card[];
  last_bet: number;
  min_raise_to: number;
  players: PlayerView[];
}

export interface PlayerActed {
  type: "player_acted";
  turn_id: string | null;
  hand_status: HandStatus;
  seat_position: number;
  nickname: string;
  action: PlayerActionType;
  bet_amount: number;
  points: number;
  status: PlayerStatus;
  last_bet: number;
  min_raise_to: number;
  pot: number;
  acting_position: number | null;
}

export interface HandShowDown {
  type: "hand_show_down";
  board: Card[];
  reveals: ShowdownReveal[];
  first_to_show?: string | null;
  second_board?: Card[];
  board_winners?: string[];
  board_winners2?: string[];
}

export interface HandEnded {
  type: "hand_ended";
  winnings: NickAmount[];
  refunds: NickAmount[];
  stacks: SeatStack[];
}

export interface UserStatusChanged {
  type: "user_status_changed";
  nickname: string;
  status: UserStatus;
  seat_position: number | null;
  new_here: boolean | null;
  sitting_out_next?: boolean;
}

export interface UserJoined {
  type: "user_joined";
  nickname: string;
}

export interface UserLeft {
  type: "user_left";
  nickname: string;
  seat_position: number | null;
}

export interface PlayerBoughtIn {
  type: "player_bought_in";
  nickname: string;
  seat_position: number;
  amount: number;
  seat_points: number;
}

export interface TopUpStatus {
  type: "top_up_status";
  hand_id: string;
  version: number;
  status: "scheduled" | "cancelled" | "applied" | "skipped";
  amount: number;
  requested: number;
  reason: string;
}

export interface HostChanged {
  type: "host_changed";
  host: string;
}

export interface TablePauseChanged {
  type: "table_pause_changed";
  paused: boolean;
}

export interface RoomConfigChanged {
  type: "room_config_changed";
  config_version?: number;
  small_blind: number;
  big_blind: number;
  buy_in: number;
  seven_deuce?: boolean;
  auto_next?: boolean;
  buy_in_min?: number;
  buy_in_max?: number;
}

export interface StateSnapshot {
  type: "state_snapshot";
  hand_id?: string | null;
  top_up_amount?: number;
  top_up_version?: number;
  host: string;
  paused?: boolean;
  config_version?: number;
  require_manual_start?: boolean;
  turn_id: string | null;
  remaining_ms?: number | null;
  next_hand?: NextHandCountdown | null;
  bust_remaining_ms?: number | null;
  bust_adding?: boolean;
  sitting_out_next?: boolean;
  room: string;
  max_seats: number;
  button_position: number;
  small_blind: number;
  big_blind: number;
  buy_in: number;
  buy_in_min?: number;
  buy_in_max?: number;
  room_status: RoomStatus;
  seats: SeatView[];
  watchers: string[];
  hand_status: HandStatus | null;
  board: Card[];
  pot: number;
  last_bet: number;
  min_raise_to: number;
  acting_position: number | null;
  players: PlayerView[];
  your_hole_cards: [Card, Card] | null;
  free_entry_vote: FreeEntryVoteView | null;
  seven_deuce?: boolean;
  auto_next?: boolean;
  action_timeout?: number;
  rit?: RitView | null;
}

export interface DMDelivered {
  type: "dm_delivered";
  msg_id: string;
  from_nick: string;
  text: string;
  created_at: string;
}

export interface DMUndelivered {
  type: "dm_undelivered";
  to_nick: string;
}

export interface DMRead {
  type: "dm_read";
  reader_nick: string;
  read_through: string;
}

export interface FreeEntryVoteUpdated {
  type: "free_entry_vote_updated";
  candidates: string[];
  voters: string[];
  approvals: string[];
}

export interface FreeEntryVoteClosed {
  type: "free_entry_vote_closed";
  passed: boolean;
  waived: string[];
}

export interface RitOffered {
  type: "rit_offered";
  players: string[];
  timeout_s: number;
}

export interface RitVoted {
  type: "rit_voted";
  nickname: string;
  agree: boolean;
}

export interface RitResolved {
  type: "rit_resolved";
  twice: boolean;
}

export interface SevenDeuceBounty {
  type: "seven_deuce_bounty";
  nickname: string;
  hole_cards: [Card, Card];
  per_player: number;
  payers: NickAmount[];
  total: number;
}

export interface ChipRequestOpened {
  type: "chip_request_opened";
  id: number;
  nickname: string;
  amount: number;
}

export interface ChipRequestClosed {
  type: "chip_request_closed";
  id: number;
  nickname: string;
  amount: number;
  outcome: "approved" | "rejected" | "cancelled";
  by?: string;
}

export interface CardsShown {
  type: "cards_shown";
  nickname: string;
  seat_position?: number | null;
  left?: Card | null;
  right?: Card | null;
}

export interface NextHandCountdown {
  type: "next_hand_countdown";
  active?: boolean;
  remaining_ms?: number;
  votes?: string[];
  eligible?: string[];
}

export interface BustedPrompt {
  type: "busted_prompt";
  seconds: number;
  adding?: boolean;
}

export interface EmoteShown {
  type: "emote_shown";
  nickname: string;
  emote: string;
}

export interface RabbitHunted {
  type: "rabbit_hunted";
  nickname: string;
  board?: Card[];
  cards?: Card[];
}

export interface ErrorMessage {
  type: "error";
  rejected_turn_id?: string | null;
  rejected_buy_in?: boolean;
  rejected_sit_out?: boolean;
  code: ErrorCode;
  detail?: string;
}

// ── client → server messages ──

export interface SitDown {
  type: "sit_down";
  seat: number;
  wait_for_big_blind?: boolean;
}

export interface BuyIn {
  type: "buy_in";
  expected_points?: number;
  seat: number;
  amount: number;
  after_hand_id?: string | null;
  top_up_version?: number;
}

export interface SetUserStatus {
  type: "set_user_status";
  status: UserStatus;
  seat?: number | null;
  config_version?: number;
  cancel_sit_out?: boolean;
}

export interface SetSmallBlind {
  type: "set_small_blind";
  amount: number;
}

export interface SetBuyIn {
  type: "set_buy_in";
  amount: number;
}

export interface LeaveRoom {
  type: "leave_room";
}

export interface StartHand {
  type: "start_hand";
  seat: number;
}

export interface PlayerAction {
  type: "player_action";
  turn_id: string;
  action: PlayerActionType;
  bet_amount?: number | null;
}

export interface OpenFreeEntryVote {
  type: "open_free_entry_vote";
}

export interface VoteFreeEntry {
  type: "vote_free_entry";
  approve: boolean;
}

export interface JoinRoom {
  type: "join_room";
  room: string;
}

export interface DirectMessage {
  type: "direct_message";
  to_nick: string;
  text: string;
}

export interface DMMarkRead {
  type: "dm_mark_read";
  peer_nick: string;
  read_through: string;
}

export interface RitVote {
  type: "rit_vote";
  agree: boolean;
}

export interface SetSevenDeuce {
  type: "set_seven_deuce";
  enabled: boolean;
}

export interface SetAutoNext {
  type: "set_auto_next";
  enabled: boolean;
}

export interface SetPaused {
  type: "set_paused";
  paused: boolean;
}

export interface TransferHost {
  type: "transfer_host";
  target: string;
}

export interface NextHandVote {
  type: "next_hand_vote";
}

export interface ExtendNextHand {
  type: "extend_next_hand";
}

export interface ShowCards {
  type: "show_cards";
  cards: number[];
}

export interface RabbitHunt {
  type: "rabbit_hunt";
}

export interface BustChoice {
  type: "bust_choice";
  choice: "add" | "watch";
}

export interface SendEmote {
  type: "send_emote";
  emote: string;
}

export interface SetBuyInLimits {
  type: "set_buy_in_limits";
  buy_in_min: number;
  buy_in_max: number;
}

// ── discriminated unions ──

export type ServerMessage =
  | HandStarted
  | HoleCards
  | HandStatusChanged
  | PlayerActed
  | HandShowDown
  | HandEnded
  | UserStatusChanged
  | UserJoined
  | UserLeft
  | PlayerBoughtIn
  | TopUpStatus
  | HostChanged
  | TablePauseChanged
  | RoomConfigChanged
  | StateSnapshot
  | DMDelivered
  | DMUndelivered
  | DMRead
  | FreeEntryVoteUpdated
  | FreeEntryVoteClosed
  | RitOffered
  | RitVoted
  | RitResolved
  | SevenDeuceBounty
  | ChipRequestOpened
  | ChipRequestClosed
  | CardsShown
  | NextHandCountdown
  | BustedPrompt
  | EmoteShown
  | RabbitHunted
  | ErrorMessage;

export type ClientMessage =
  | SitDown
  | BuyIn
  | SetUserStatus
  | SetSmallBlind
  | SetBuyIn
  | LeaveRoom
  | StartHand
  | PlayerAction
  | OpenFreeEntryVote
  | VoteFreeEntry
  | JoinRoom
  | DirectMessage
  | DMMarkRead
  | RitVote
  | SetSevenDeuce
  | SetAutoNext
  | SetPaused
  | TransferHost
  | NextHandVote
  | ExtendNextHand
  | ShowCards
  | RabbitHunt
  | BustChoice
  | SendEmote
  | SetBuyInLimits;

// ── emoji catalog (private messages; backend passthrough, see messaging.md / changes/0034) ──

export type EmojiCode = "smile" | "laugh" | "cry" | "cool" | "thinking" | "poker_face" | "thumbs_up" | "clap" | "fire" | "gg" | "fold" | "all_in";

export interface EmojiMeta {
  label: string;
  glyph: string;
}

export const EMOJI_CATALOG: Record<EmojiCode, EmojiMeta> = {
  "smile": { label: "微笑", glyph: "😊" },
  "laugh": { label: "大笑", glyph: "😂" },
  "cry": { label: "哭", glyph: "😭" },
  "cool": { label: "酷", glyph: "😎" },
  "thinking": { label: "思考", glyph: "🤔" },
  "poker_face": { label: "扑克脸", glyph: "😐" },
  "thumbs_up": { label: "赞", glyph: "👍" },
  "clap": { label: "鼓掌", glyph: "👏" },
  "fire": { label: "火", glyph: "🔥" },
  "gg": { label: "打得好", glyph: "🎉" },
  "fold": { label: "弃牌", glyph: "🏳️" },
  "all_in": { label: "全下", glyph: "🟢" },
};
