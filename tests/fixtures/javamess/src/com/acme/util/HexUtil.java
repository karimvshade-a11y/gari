package com.acme.util;
import com.acme.maps.Table;
public class HexUtil {
    public static int parse(String s) { return Integer.parseInt(s, 16); }
    public static Table makeTable() { return new Table(); }
}
