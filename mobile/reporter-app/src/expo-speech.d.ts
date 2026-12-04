declare module 'expo-speech' {
  export interface Voice { identifier: string; language: string }
  export function getAvailableVoicesAsync(): Promise<Voice[]>;
  export function speak(text: string, options?: { language?: string; voice?: string; rate?: number }): void;
  export function stop(): Promise<void>;
}
