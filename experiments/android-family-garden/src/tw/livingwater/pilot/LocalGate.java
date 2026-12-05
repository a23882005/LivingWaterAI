package tw.livingwater.pilot;
/** Convenience prompt only; does not authenticate ChatGPT or Google Drive. */
final class LocalGate {
 static final String[] NAMES={"Arthur","Joseph","MOU","Lilian"};
 private static final String[] CODES={"__PIN_ARTHUR__","__PIN_JOSEPH__","__PIN_MOU__","__PIN_LILIAN__"};
 static boolean matches(int member,String input){
  return member>=0 && member<CODES.length && CODES[member].equals(input);
 }
}
