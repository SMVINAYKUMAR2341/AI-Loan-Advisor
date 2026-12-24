import { useState, useRef, useEffect } from 'react';
import { MessageSquare, X, Send, Bot, User } from 'lucide-react';
import { useLocation } from 'react-router-dom';
import { API_BASE_URL, getToken } from '@/services/api';

interface Message {
    id: string;
    role: 'bot' | 'user';
    content: string;
    timestamp: Date;
}

const INITIAL_MESSAGE: Message = {
    id: '1',
    role: 'bot',
    content: "Ask me about loans, coding or any other topic. For questions about your application, documents or account, sign in. Please leave out personal information, passwords and account numbers.",
    timestamp: new Date(),
};

export function AIChatbot() {
    const path = useLocation().pathname.replace(/\/+$/, '');
    const generalOnly = ['/participant', '/estimate', '/schemes'].includes(path);
    const [, refresh] = useState(0);
    useEffect(() => {
        const reset = () => refresh(value => value + 1);
        window.addEventListener('storage', reset);
        return () => window.removeEventListener('storage', reset);
    }, []);
    const token = generalOnly ? null : getToken();
    return <Conversation key={generalOnly ? path : token || 'guest'} token={token} />;
}

interface Turn {
    question: string;
    response: string;
    sources: string[];
    timestamp: string;
    session_id: string;
}

function displayTurn(turn: Turn, index: number): Message[] {
    const timestamp = new Date(turn.timestamp);
    const refs = turn.sources.length ? '\nGuides: ' + turn.sources.join(', ') : '';
    return [
        { id: 'q' + index, role: 'user', content: turn.question, timestamp },
        { id: 'a' + index, role: 'bot', content: turn.response + refs, timestamp },
    ];
}

function Conversation({ token }: { token: string | null }) {
    const [isOpen, setIsOpen] = useState(false);
    useEffect(() => {
        const open = () => setIsOpen(true);
        window.addEventListener('loan:chat', open);
        return () => window.removeEventListener('loan:chat', open);
    }, []);
    const [messages, setMessages] = useState<Message[]>([INITIAL_MESSAGE]);
    const [input, setInput] = useState('');
    const [isTyping, setIsTyping] = useState(false);
    const sendingRef = useRef(false);
    const messagesEndRef = useRef<HTMLDivElement>(null);

    const [notice, setNotice] = useState('');
    const scrollToBottom = () => {
        messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
    };

    useEffect(() => {
        scrollToBottom();
    }, [messages, notice]);

    const [session, setSession] = useState<string>();
    const [ready, setReady] = useState(!token);
    const [ticketBusy, setTicketBusy] = useState(false);
    const ticketPending = useRef(false);
    useEffect(() => {
        if (!isOpen || !token || ready || token !== getToken()) return;
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 2500);
        let active = true;
        fetch(API_BASE_URL + '/chat/history', {
            headers: { Authorization: 'Bearer ' + token }, signal: controller.signal, cache: 'no-store',
        }).then(async response => {
            if (!response.ok) throw new Error();
            const turns: Turn[] = await response.json();
            if (!active || token !== getToken()) return;
            setSession(turns[0]?.session_id);
            setMessages([INITIAL_MESSAGE, ...turns.flatMap(displayTurn)]);
        }).catch(() => {
            if (active) setNotice('History unavailable. Your next message starts a new chat.');
        }).finally(() => {
            clearTimeout(timer);
            if (active) setReady(true);
        });
        return () => { active = false; controller.abort(); };
    }, [isOpen, token, ready]);

    const post = (path: string, body: object) => fetch(API_BASE_URL + path, {
        method: 'POST',
        headers: { ...(token ? { Authorization: 'Bearer ' + token } : {}), 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(path.startsWith('/chat') ? 150000 : 30000),
    });

    const contactSupport = async () => {
        if (!token || ticketPending.current || token !== getToken()) return;
        if (!window.confirm('Create a support ticket requesting a human reply? Your chat will not be shared.')) return;
        ticketPending.current = true;
        setTicketBusy(true);
        try {
            const response = await post('/tickets', {
                subject: 'Advisor follow-up', category: 'General', priority: 'Medium',
                initial_message: 'Please follow up with me about a loan question in Support.',
            });
            if (!response.ok) throw new Error();
            setNotice('Ticket created. Add details in Dashboard > Support.');
        } catch {
            setNotice('Could not confirm ticket creation. Check Support before retrying.');
        } finally {
            ticketPending.current = false;
            setTicketBusy(false);
        }
    };

    const handleSend = async () => {
        if (!ready || (token && token !== getToken()) || sendingRef.current || !input.trim()) return;
        sendingRef.current = true;
        const currentInput = input.trim();
        setInput('');
        setNotice('');
        const sentAt = new Date();
        setMessages(prev => [
            INITIAL_MESSAGE,
            ...prev.slice(1).slice(-38),
            { id: 'q-' + Date.now(), role: 'user', content: currentInput, timestamp: sentAt },
        ]);
        setIsTyping(true);
        try {
            const response = await post(token ? '/chat' : '/chat/public', token ? { message: currentInput, session_id: session } : { message: currentInput });
            if (response.status === 503) {
                setNotice('AI is busy or unavailable. Your question is ready to retry.');
                setMessages(prev => prev.slice(0, -1));
                setInput(currentInput);
                return;
            }
            if (response.status === 404 && session) {
                setSession(undefined);
                setMessages([INITIAL_MESSAGE]);
                setNotice('Chat expired. Send again to start a new chat.');
                setInput(currentInput);
                return;
            }
            if (response.status === 401 || response.status === 403) {
                setMessages([INITIAL_MESSAGE]);
                throw new Error('expired');
            }
            if (!response.ok) throw new Error();
            const data: Turn & {provider?: string} = await response.json();
            if (token && token !== getToken()) return;
            if (typeof data.response !== 'string' || !data.response.trim()) throw new Error();
            setNotice(data.provider === 'local' ? 'Generated by local AI' : 'AI unavailable - Showing a loan guide');
            setSession(data.session_id);
            setMessages(prev => [
                INITIAL_MESSAGE,
                ...prev.slice(1).slice(-39),
                { id: 'a-' + Date.now(), role: 'bot', content: data.response + (data.sources?.length ? '\nGuides: ' + data.sources.join(', ') : ''), timestamp: data.timestamp ? new Date(data.timestamp) : new Date() },
            ]);
        } catch (error) {
            if (token && token !== getToken()) return;
            const expired = error instanceof Error && error.message === 'expired';
            setNotice(expired ? 'Sign in again for private chat. Showing offline help.' : 'Offline help · Live chat unavailable');
            setMessages(prev => [...prev, { id: 'offline-' + Date.now(), role: 'bot',
                content: getFallbackResponse(currentInput), timestamp: new Date() }]);
        } finally {
            sendingRef.current = false;
            setIsTyping(false);
        }
    };

    // Fallback responses when API is unavailable
    const getFallbackResponse = (query: string): string => {
        if (/\b(otp|password|pin|fraud|scam)\b/i.test(query)) return 'Keep passwords, PINs and OTPs out of chat. For suspicious activity, contact your bank through its official support channel.';
        if (/\b(paid|pay|payments?|repayments?|debited|overdue)\b/i.test(query)) return 'Check Repayments for your schedule and payment history. If money was debited but the payment is missing, contact Support before retrying.';
        if (/\b(emi|emis|installments?|instalments?)\b/i.test(query)) return 'EMI means Equated Monthly Instalment. It is the scheduled monthly repayment of a loan. The amount depends on the principal, interest rate and repayment period.';
        if (/\b(kyc|documents?|upload|verification)\b/i.test(query)) return 'Open your loan application and check the document checklist and review notes. Upload documents only through the secure upload form.';
        if (/\b(status|track|pending|applications?)\b/i.test(query)) return 'Sign in and open My Loans to view the latest review status and any requested corrections. Offline help cannot check your account.';
        if (/\b(schemes?|subsidy|student)\b/i.test(query)) return 'Open Find Schemes and filter by location and eligibility. Confirm current terms with the official scheme provider.';
        if (/\b(eligible|eligibility|score|credit|estimate|approval)\b/i.test(query)) return 'Private Estimate can help you explore eligibility. The lender reviews verified information before making a decision.';
        return 'I can answer basic questions about EMI, repayment, KYC, application status, eligibility and schemes offline. For other questions, try live chat again shortly.';
    };

    const handleKeyPress = (e: React.KeyboardEvent) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            handleSend();
        }
    };

    return (
        <>
            {/* Floating Chat Button */}
            {!isOpen && (
                <button
                    onClick={() => setIsOpen(true)}
                    className="fixed bottom-6 right-6 z-50 flex items-center gap-2 px-4 py-3 rounded-full bg-gradient-to-r from-cyan-500 to-teal-500 text-white shadow-lg hover:shadow-xl hover:scale-105 transition-all duration-300 group"
                >
                    <MessageSquare className="w-5 h-5" />
                    <span className="font-medium">AI Advisor</span>
                    <span className="absolute -top-1 -right-1 w-3 h-3 bg-green-400 rounded-full animate-pulse" />
                </button>
            )}

            {/* Chat Window */}
            {isOpen && (
                <div className="fixed bottom-4 right-4 z-[1000] w-[380px] max-w-[calc(100vw-2rem)] h-[520px] max-h-[calc(100dvh-2rem)] rounded-2xl overflow-hidden shadow-2xl border border-gray-700/50 flex flex-col bg-[#0f1419] animate-in slide-in-from-bottom-5 duration-300">
                    {/* Header */}
                    <div className="flex items-center justify-between px-4 py-3 bg-gradient-to-r from-[#1a2332] to-[#0f1419] border-b border-gray-700/50">
                        <div className="flex items-center gap-3">
                            <div className="w-10 h-10 rounded-xl bg-gradient-to-br from-cyan-500/20 to-teal-500/20 flex items-center justify-center border border-cyan-500/30">
                                <Bot className="w-5 h-5 text-cyan-400" />
                            </div>
                            <div>
                                <h3 className="font-semibold text-white text-sm">AI Credit Advisor</h3>
                                <div className="flex items-center gap-1.5">
                                    <span className="w-2 h-2 bg-green-400 rounded-full animate-pulse" />
                            <span className="text-xs text-gray-400">{token ? 'Private assistant' : 'General guidance'}</span>
                                </div>
                            </div>
                        </div>
                        <button
                            onClick={() => setIsOpen(false)}
                            aria-label="Close advisor"
                            className="p-2 rounded-lg hover:bg-gray-700/50 transition-colors text-gray-400 hover:text-white"
                        >
                            <X className="w-5 h-5" />
                        </button>
                    </div>

                    {/* Messages */}
                    <div className="flex-1 overflow-y-auto p-4 space-y-4 scrollbar-thin scrollbar-thumb-gray-700 scrollbar-track-transparent">
                        {messages.map((message) => (
                            <div
                                key={message.id}
                                className={`flex gap-3 ${message.role === 'user' ? 'justify-end' : 'justify-start'}`}
                            >
                                {message.role === 'bot' && (
                                    <div className="w-8 h-8 rounded-lg bg-cyan-500/10 flex items-center justify-center flex-shrink-0 border border-cyan-500/20">
                                        <Bot className="w-4 h-4 text-cyan-400" />
                                    </div>
                                )}
                                <div
                                    className={`max-w-[75%] rounded-2xl px-4 py-2.5 ${message.role === 'user'
                                        ? 'bg-gradient-to-r from-cyan-600 to-teal-600 text-white rounded-br-sm'
                                        : 'bg-[#1a2332] text-gray-200 rounded-bl-sm border border-gray-700/50'
                                        }`}
                                >
                                    <p className="text-sm whitespace-pre-line leading-relaxed">{message.content}</p>
                                </div>
                                {message.role === 'user' && (
                                    <div className="w-8 h-8 rounded-lg bg-cyan-500/20 flex items-center justify-center flex-shrink-0">
                                        <User className="w-4 h-4 text-cyan-300" />
                                    </div>
                                )}
                            </div>
                        ))}

                        {isTyping && (
                            <div className="flex gap-3 justify-start">
                                <div className="w-8 h-8 rounded-lg bg-cyan-500/10 flex items-center justify-center flex-shrink-0 border border-cyan-500/20">
                                    <Bot className="w-4 h-4 text-cyan-400" />
                                </div>
                                <div className="bg-[#1a2332] rounded-2xl rounded-bl-sm px-4 py-3 border border-gray-700/50">
                                    <div role="status" className="flex items-center gap-1.5 text-xs text-gray-300">Thinking
                                        <span className="w-2 h-2 bg-cyan-400 rounded-full animate-bounce" style={{ animationDelay: '0ms' }} />
                                        <span className="w-2 h-2 bg-cyan-400 rounded-full animate-bounce" style={{ animationDelay: '150ms' }} />
                                        <span className="w-2 h-2 bg-cyan-400 rounded-full animate-bounce" style={{ animationDelay: '300ms' }} />
                                    </div>
                                </div>
                            </div>
                        )}
                        {notice && <p role="status" className="text-xs text-gray-300">{notice}</p>}
                        <div ref={messagesEndRef} />
                    </div>

                    {token && <div className="flex justify-between px-4 py-2 text-xs text-cyan-300">
                        <button disabled={!ready || isTyping} onClick={() => {
                            setSession(undefined);
                            setMessages([INITIAL_MESSAGE]);
                            setNotice('');
                            setInput('');
                        }}>New chat</button>
                        <button disabled={ticketBusy} onClick={contactSupport}>Contact support</button>
                    </div>}
                    {/* Input */}
                    <div className="p-3 border-t border-gray-700/50 bg-[#0a0e14]">
                        <div className="flex items-center gap-2 bg-[#1a2332] rounded-xl px-4 py-2 border border-gray-700/50 focus-within:border-cyan-500/50 transition-colors">
                            <input
                                type="text"
                                value={input}
                                onChange={(e) => setInput(e.target.value)}
                                onKeyPress={handleKeyPress}
                                maxLength={1000}
                                disabled={!ready || isTyping}
                                placeholder={token ? 'Ask a question...' : 'Ask a question...'}
                                className="flex-1 bg-transparent text-white text-sm placeholder-gray-500 outline-none"
                            />
                            <button
                                onClick={handleSend}
                                disabled={!ready || !input.trim() || isTyping}
                                className="p-2 rounded-lg bg-gradient-to-r from-cyan-500 to-teal-500 text-white disabled:opacity-50 disabled:cursor-not-allowed hover:shadow-lg transition-all"
                            >
                                <Send className="w-4 h-4" />
                            </button>
                        </div>
                    </div>
                </div>
            )}
        </>
    );
}

export default AIChatbot;
